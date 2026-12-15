"""图节点（§8.3/§8.4）。每个节点：读 state → 调 LLM（stub/real 统一接口）→ 落库 → 更新 state。"""
from __future__ import annotations

import json
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.llm import SYSTEM_PREFIX, get_llm
from app.agents.state import (
    CodeGen,
    Evaluation,
    Intent,
    MethodProposal,
    PlanCard,
)
from app.db import models
from app.db.base import SessionLocal
from app.services import invalidation

logger = logging.getLogger(__name__)


def _dataset_profiles(db: Session, project_id: str) -> list[dict]:
    """数据画像摘要（给 LLM 的上下文，§4.1 Dataset Profiler 输出）。"""
    dss = db.scalars(
        select(models.Dataset).where(
            models.Dataset.project_id == project_id, models.Dataset.status == "ready"
        )
    ).all()
    out = []
    for ds in dss:
        prof = ds.profile or {}
        cols = [
            {"name": c.get("name"), "type": c.get("type"),
             "missing": c.get("missing_count"), "unique": c.get("unique_count")}
            for c in (prof.get("columns") or [])[:30]  # 截断防 token 爆炸
        ]
        out.append({
            "dataset_id": ds.id, "name": ds.name, "rows": ds.row_count,
            "columns": cols, "warnings": prof.get("warnings", [])[:5],
        })
    return out


def _update_run(db: Session, run_id: str, **fields) -> None:
    run = db.get(models.AnalysisRun, run_id)
    if run:
        for k, v in fields.items():
            setattr(run, k, v)
        db.commit()


def _assistant_message(db: Session, project_id: str, content: str, payload: dict | None = None) -> models.Message:
    m = models.Message(
        project_id=project_id, role="assistant", content=content, payload=payload or {}
    )
    db.add(m)
    db.commit()
    return m


# ---------------- intent_router（AC-01~06） ----------------
INTENT_PROMPT = """判断用户任务类型并选择工具。

任务特征（few-shot，PRD §6.1）：
- 查询/筛选/连接/聚合 → tools=["sql"]
- 描述统计/假设检验/回归/可视化 → tools=["statistics","r"]
- 先查询整理再做统计分析 → tools=["sql","statistics","r"]
- 单一语言问题（如"用 R 算均值"）→ 只调度相关能力
- 概念问答（"什么是窗口函数/方差分析"）→ task_type=knowledge_qa，不执行代码
用户明确说"只用 R / 不要用 SQL" → selected_tools 不含 sql，理由必须记录该约束。

可用数据集：{datasets}

用户消息：{message}"""


def node_intent_router(state: dict) -> dict:
    with SessionLocal() as db:
        profiles = _dataset_profiles(db, state["project_id"])
        llm = get_llm()
        intent = llm.structured(
            INTENT_PROMPT.format(
                datasets=[(p["name"], p["rows"], [c["name"] for c in p["columns"]]) for p in profiles],
                message=state["user_message"],
            ),
            Intent,
            system=SYSTEM_PREFIX,
            node="intent_router",
        )
        _update_run(db, state["run_id"], status="routing")
        return {
            "task_type": intent.task_type,
            "selected_tools": intent.selected_tools,
            "tool_selection_reason": intent.tool_selection_reason,
            "dataset_profiles": profiles,
        }


# ---------------- qa_answer（AC-04/05：不执行代码） ----------------
def node_qa_answer(state: dict) -> dict:
    with SessionLocal() as db:
        llm = get_llm()
        answer = llm.chat([
            {"role": "system", "content": SYSTEM_PREFIX},
            {"role": "user", "content": f"用户提问（请解释概念、给示例与常见误区，不执行代码）：{state['user_message']}"},
        ])
        _assistant_message(db, state["project_id"], answer, payload={
            "routing": {"task_type": "knowledge_qa", "selected_tools": [], "reason": "概念问答"}
        })
        _update_run(db, state["run_id"], status="report_ready")  # 知识问答无报告，终端态
        return {}


# ---------------- stat_method（方法推荐） ----------------
METHOD_PROMPT = """为研究问题推荐统计方法。要求：
- 依据变量类型/组数/研究设计选择（如 1 个多水平分组变量 + 连续因变量 → 单因素方差分析）
- 必须给出适用条件、需要的诊断检查（正态性/方差齐性等）、不满足时的替代方法

研究问题：{question}
数据画像：{profiles}
用户消息：{message}"""


def node_stat_method(state: dict) -> dict:
    llm = get_llm()
    proposal = llm.structured(
        METHOD_PROMPT.format(
            question=state["user_message"],
            profiles=state.get("dataset_profiles", []),
            message=state["user_message"],
        ),
        MethodProposal,
        system=SYSTEM_PREFIX,
        node="stat_method",
    )
    return {"method_proposal": proposal.model_dump()}


# ---------------- plan_generator（附录 A 计划卡） ----------------
PLAN_PROMPT = """生成分析计划卡片。全部字段必填：
- 关键变量或条件不明时输出 missing_info（不要猜测，AC-11）
- data_processing 描述 SQL 的职责与输出粒度
- statistical_method 含 why/applicability/diagnostics/fallback

数据画像：{profiles}
方法建议：{method}
用户消息：{message}"""


def node_plan_generator(state: dict) -> dict:
    with SessionLocal() as db:
        llm = get_llm()
        plan = llm.structured(
            PLAN_PROMPT.format(
                profiles=state.get("dataset_profiles", []),
                method=state.get("method_proposal", {}),
                message=state["user_message"],
            ),
            PlanCard,
            system=SYSTEM_PREFIX,
            node="plan_generator",
        )

        # 落库：plan V<D-007 项目内递增>
        max_v = db.scalar(
            select(models.AnalysisPlan.version)
            .where(models.AnalysisPlan.project_id == state["project_id"])
            .order_by(models.AnalysisPlan.version.desc()).limit(1)
        ) or 0
        row = models.AnalysisPlan(
            project_id=state["project_id"], version=max_v + 1,
            content=plan.model_dump(mode="json"), status="awaiting_approval",
        )
        db.add(row)
        db.commit()

        _assistant_message(db, state["project_id"],
                           f"已生成分析计划（V{row.version}），请确认后开始执行。", payload={
                               "routing": {
                                   "task_type": "data_analysis",
                                   "selected_tools": state.get("selected_tools", []),
                                   "reason": state.get("tool_selection_reason", ""),
                               },
                               "plan_id": row.id, "plan_version": row.version,
                           })
        _update_run(db, state["run_id"], status="awaiting_approval",
                    waiting_on={"type": "plan_approval", "plan_id": row.id})
        return {
            "plan_id": row.id, "plan_version": row.version, "plan_status": "awaiting_approval",
            "approval_required": True,
            # missing_info 非空 → 走 clarify（AC-11）
            "clarify_question": plan.missing_info[0] if plan.missing_info else None,
        }


# ---------------- clarify_user（AC-11 中断问询） ----------------
def node_clarify_user(state: dict) -> dict:
    """以 interrupt 暂停等待用户补充答案（REST 检测 waiting_on=clarify 时用消息 resume）。"""
    q = state.get("clarify_question") or "请补充关键信息"
    with SessionLocal() as db:
        _assistant_message(db, state["project_id"], f"为了制定准确的分析计划，请补充：{q}")
        _update_run(db, state["run_id"], status="awaiting_approval",
                    waiting_on={"type": "clarify", "question": q})
    from langgraph.types import interrupt

    answer = interrupt({"type": "clarify", "question": q})
    ans = answer.get("answer") if isinstance(answer, dict) else str(answer)
    # 回答并入消息上下文，供重新规划使用
    with SessionLocal() as db:
        m = models.Message(project_id=state["project_id"], role="user", content=ans)
        db.add(m)
        db.commit()
    return {"clarify_question": None, "user_message": f"{state.get('user_message', '')}（补充：{ans}）"}


# ---------------- codegen（§7.1/§7.2 硬约定写进提示词） ----------------
SQL_PROMPT = """生成 DuckDB SQL。硬约束：
- 只用注册视图：{tables}（表名=数据集名）
- DuckDB 方言；只读环境，禁止任何写操作
- 必须以返回结果集的 SELECT 结尾
- 输出粒度须与分析计划一致

分析计划：{plan}"""


def node_sql_codegen(state: dict) -> dict:
    with SessionLocal() as db:
        plan = db.get(models.AnalysisPlan, state["plan_id"])
        llm = get_llm()
        out = llm.structured(
            SQL_PROMPT.format(
                tables=[p["name"] for p in state.get("dataset_profiles", [])],
                plan=plan.content if plan else {},
            ),
            CodeGen,
            system=SYSTEM_PREFIX,
            node="sql_codegen",
        )
        cv = invalidation.save_code_version(
            db, state["project_id"], "sql", out.code, source="agent", plan_id=state["plan_id"]
        )
        _update_run(db, state["run_id"], status="executing", waiting_on=None)
        return {"sql_code": out.code, "sql_code_version": cv.version}


def node_sql_exec(state: dict) -> dict:
    with SessionLocal() as db:
        cv = db.scalar(
            select(models.CodeVersion)
            .where(models.CodeVersion.project_id == state["project_id"],
                   models.CodeVersion.language == "sql")
            .order_by(models.CodeVersion.version.desc()).limit(1)
        )
        try:
            execution = invalidation.run_sql_execution(
                db, state["project_id"], state["user_id"], cv, trigger="agent"
            )
            am = None
            if execution.status == "succeeded":
                from app.services.artifacts import ArtifactManager

                am = ArtifactManager(db).current_valid(state["project_id"], "sql_product")
            return {
                "execution_status": execution.status,
                "sql_result_artifact_id": am.id if am else None,
                "error": execution.error if execution.status != "succeeded" else None,
            }
        except Exception as e:  # noqa: BLE001
            return {"execution_status": "failed", "error": {"stage": "sql_exec", "message": str(e)}}


R_PROMPT = """生成 R 分析代码。硬约束（§7.2 契约）：
- 输入数据已在环境中：data.frame 名为 data（SQL 交接产物或数据集），禁止 read.csv
- 分析前先过滤缺失：data <- data[stats::complete.cases(data[, c(DEP, 分组列)]), ]（数据可能含 NA）
- 统计计算用真实包：aov/t.test/chisq.test 等与 car::leveneTest
- 诊断与主方法都要做（正态性/方差齐性等，见计划）
- 图表用 ggplot2：ggsave("outputs/chart_<名称>.png", width=8, height=5, dpi=150)，轴标签中文
- result$charts 只写文件名（如 "chart_region_boxplot.png"），不要带 outputs/ 路径前缀，
  且必须与 ggsave 的文件名完全一致
- 结果必须写入契约：jsonlite::write_json(result, "outputs/result.json", auto_unbox=TRUE, na="null", digits=16)
  字段：method/inputs/statistics/diagnostics/narrative/charts（附录 B）
- 因变量列名：{dep}

分析计划：{plan}
数据列：{columns}"""


def node_r_codegen(state: dict) -> dict:
    with SessionLocal() as db:
        plan = db.get(models.AnalysisPlan, state["plan_id"])
        dep = ""
        if plan and plan.content:
            kvs = plan.content.get("key_variables", [])
            dep = next((kv["name"] for kv in kvs if kv.get("role") == "dependent"), "")
        llm = get_llm()
        out = llm.structured(
            R_PROMPT.format(
                dep=dep, plan=plan.content if plan else {},
                columns=[c["name"] for p in state.get("dataset_profiles", []) for c in p["columns"]],
            ),
            CodeGen,
            system=SYSTEM_PREFIX,
            node="r_codegen",
        )
        cv = invalidation.save_code_version(
            db, state["project_id"], "r", out.code, source="agent", plan_id=state["plan_id"]
        )
        _update_run(db, state["run_id"], status="executing", waiting_on=None)
        return {"r_code": out.code, "r_code_version": cv.version}


def node_r_exec(state: dict) -> dict:
    with SessionLocal() as db:
        cv = db.scalar(
            select(models.CodeVersion)
            .where(models.CodeVersion.project_id == state["project_id"],
                   models.CodeVersion.language == "r")
            .order_by(models.CodeVersion.version.desc()).limit(1)
        )
        try:
            execution = invalidation.run_r_execution(
                db, state["project_id"], state["user_id"], cv, trigger="agent"
            )
            am = None
            if execution.status == "succeeded":
                from app.services.artifacts import ArtifactManager

                am = ArtifactManager(db).current_valid(state["project_id"], "r_result")
            return {
                "execution_status": execution.status,
                "r_result_artifact_id": am.id if am else None,
                "error": execution.error if execution.status != "succeeded" else None,
            }
        except Exception as e:  # noqa: BLE001
            return {"execution_status": "failed", "error": {"stage": "r_exec", "message": str(e)}}


# ---------------- evaluator（确定性检查 + LLM 复核，§8.4） ----------------
def node_evaluator(state: dict) -> dict:
    with SessionLocal() as db:
        from app.services.pipeline import evaluate_execution_set

        verdict = evaluate_execution_set(db, state["project_id"], state.get("plan_id"))
        _update_run(db, state["run_id"], status="evaluating")

        from app.services.artifacts import ArtifactManager
        from app.services.pipeline import _read_result

        r_art = ArtifactManager(db).current_valid(state["project_id"], "r_result")
        result = _read_result(r_art) if r_art else {}
        review_prompt = (
            "复核以下真实执行结果的统计数值与 narrative 结论是否一致、是否夸大。"
            "数值以 statistics 为依据；诊断仅描述假设检查，不据此否认所有计算。"
            "简短返回通过与问题清单。\n"
            + json.dumps({"result": result, "deterministic": verdict.model_dump()}, ensure_ascii=False)
        )
        # LLM 复核（轻量；DeepSeek 思考模型可能超时 → 兜底采纳确定性结论，D-036）
        ev = None
        try:
            import concurrent.futures

            llm = get_llm()
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                fut = pool.submit(
                    llm.structured,
                    review_prompt,
                    Evaluation,
                    system=SYSTEM_PREFIX,
                    node="evaluator",
                )
                ev = fut.result(timeout=45)
        except Exception:  # noqa: BLE001 —— 超时/失败采纳确定性结论
            logger.warning("evaluator LLM 复核跳过（超时/失败），采纳确定性检查结论")
            ev = None

        passed = verdict.passed and (ev.passed if ev else True)
        issues = verdict.issues + ([i for i in ev.issues] if ev else [])
        return {
            "evaluation": {"passed": passed, "issues": [i.model_dump() for i in issues]},
            "execution_status": state.get("execution_status", "evaluated"),
        }
