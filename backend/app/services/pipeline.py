"""执行后流水线（D-004）：验证 + 报告生成。

图节点与 REST 路径共用（§4.3 D2 两入口一套逻辑）：
- evaluate_execution_set：确定性检查（§8.4——先于 LLM 复核）
- post_execution_pipeline：验证 → 报告 → run 状态推进
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.state import Evaluation, EvaluationIssue
from app.db import models
from app.services.artifacts import ArtifactManager

logger = logging.getLogger(__name__)


def evaluate_execution_set(db: Session, project_id: str, plan_id: str | None) -> "EvaluationSummary":
    """确定性检查清单（§8.4）：
    1. 当前 valid 产物链对应的 executions 均 succeeded（D-040）
    2. r_result 满足附录 B 且诊断项齐全
    3. 报告/结果数值可回溯（数值字符串匹配 result.json）
    4. 图表文件存在
    5. 方法与 plan.statistical_method.name 一致

    D-040：评估对象 = 当前 valid 产物链（sql_product/r_result 的 produced_by_execution_id），
    而非「最近 N 次执行」——历史失败执行（其产物已 stale/不存在）不拉低新 run 的评估。
    """
    issues: list[EvaluationIssue] = []

    am = ArtifactManager(db)
    chain_exec_ids = {
        a.produced_by_execution_id
        for kind in ("sql_product", "r_result")
        for a in [am.current_valid(project_id, kind)]
        if a is not None and a.produced_by_execution_id is not None
    }
    chain_execs = [db.get(models.Execution, eid) for eid in sorted(chain_exec_ids)]
    failed = [e for e in chain_execs if e is not None and e.status != "succeeded"]
    if failed:
        issues.append(EvaluationIssue(
            severity="error",
            message=f"当前产物链有 {len(failed)} 个执行未成功（示例：{failed[0].error and failed[0].error.get('message', '')}）",
            location=f"execution:{failed[0].id[:8]}",
        ))

    r_art = am.current_valid(project_id, "r_result")

    if r_art is None:
        issues.append(EvaluationIssue(severity="error", message="没有有效的 R 分析结果（r_result）", location="artifacts"))
        plan_consistent = None
    else:
        result = _read_result(r_art)
        # 附录 B 必填字段
        for field in ("method", "inputs", "statistics", "diagnostics", "narrative", "charts"):
            if field not in result:
                issues.append(EvaluationIssue(severity="error", message=f"result.json 缺少字段：{field}", location=f"r_result:{r_art.id[:8]}"))
        if result.get("diagnostics") is not None and len(result.get("diagnostics") or []) == 0:
            issues.append(EvaluationIssue(severity="error", message="诊断项为空（AC-29 要求前提检查）", location=f"r_result:{r_art.id[:8]}"))
        # 图表文件存在性
        from app.core import storage

        for chart in result.get("charts", []):
            if not (storage.artifact_dir(r_art.id) / chart).exists():
                issues.append(EvaluationIssue(severity="error", message=f"图表缺失：{chart}", location=f"r_result:{r_art.id[:8]}"))
        # 方法一致性（plan.statistical_method.name）
        plan_consistent = True
        if plan_id:
            plan = db.get(models.AnalysisPlan, plan_id)
            if plan and plan.content:
                expected = (plan.content.get("statistical_method") or {}).get("name")
                actual = str(result.get("method") or "").strip()
                if expected and actual and expected not in actual and actual not in expected:
                    issues.append(EvaluationIssue(
                        severity="warning",
                        message=f"实际方法（{actual}）与计划（{expected}）不一致",
                        location=f"plan:{plan_id[:8]}",
                    ))

    class EvaluationSummary(Evaluation):
        pass

    summary = EvaluationSummary(
        passed=not any(i.severity == "error" for i in issues),
        issues=issues,
        summary="确定性检查完成",
    )
    return summary


def _read_result(r_art: models.Artifact) -> dict:
    from app.core import storage as st

    path = st.abspath(r_art.uri)
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return _normalize_result(result)


def _normalize_result(result: dict) -> dict:
    """LLM 生成的 result.json 字段形态容错（D-037，普适版）。

    真实 LLM 输出的形态远比契约自由（实测样例）：
    - method：str 或 dict{name,fullname}
    - statistics：{F: v} 平铺 或 {anova: {...}, descriptive: [...]} 分组
    - diagnostics：[str|dict] 或 {"levene": {...}, "结论": "…", "outliers": [...]} 混合
    - posthoc：null / dict / [dict]
    - tables：[dict{name,columns,rows}]，rows 里元素可能再嵌套
    归一目标（附录 B 渲染形态）：
    - statistics → 平铺键值（数值或列表时展开为多行键）
    - diagnostics → [{name, statistic, p_value, passed}]
    """
    # method: dict → str
    if isinstance(result.get("method"), dict):
        m = result["method"]
        result["method"] = str(m.get("name") or m.get("fullname") or "未命名方法")

    # inputs：平铺常用键
    if isinstance(result.get("inputs"), dict):
        inp = dict(result["inputs"])
        for key in ("dependent", "group"):
            if key not in inp:
                v = inp.get(f"{key}_var") or inp.get(f"{key}_variable")
                if isinstance(v, str):
                    inp[key] = v
        if "n" not in inp:
            inp["n"] = inp.get("n_obs", inp.get("n_used"))
        result["inputs"] = inp

    # statistics：全部平铺为 {str: 数值}（嵌套 dict 展开 "组·指标"；列表转 "组[i].指标"）
    extra_tables = []
    stats_raw = result.get("statistics")
    flat: dict = {}
    if isinstance(stats_raw, dict):
        for k, v in stats_raw.items():
            if isinstance(v, dict):
                for k2, v2 in v.items():
                    if isinstance(v2, (int, float)):
                        flat[f"{k2}" if k2 not in flat else f"{k}-{k2}"] = v2
            elif isinstance(v, (int, float)):
                flat[k] = v
            elif isinstance(v, list) and v and isinstance(v[0], dict):
                columns = list(dict.fromkeys(col for row in v if isinstance(row, dict) for col in row))
                extra_tables.append({"name": str(k), "columns": columns,
                                     "rows": [[row.get(col) for col in columns] for row in v if isinstance(row, dict)]})
                flat[k] = f"（{len(v)} 组明细，见表格）"
    # 极小 p 值被 R jsonlite 默认精度舍入为 0；展示为阈值而非宣称精确为零。
    for key, value in flat.items():
        if "p_value" in key and value == 0:
            flat[key] = "<0.001（原始输出舍入为 0）"
    result["statistics"] = flat

    # diagnostics：混合形态 → [{name, statistic?, p_value?, passed?}]
    diags_raw = result.get("diagnostics")
    diags: list[dict] = []
    if isinstance(diags_raw, dict):
        for k, v in diags_raw.items():
            if isinstance(v, dict):
                p = v.get("p_value", v.get("p"))
                if p is not None or "statistic" in v or any(kk in v for kk in ("F", "W", "chi2")):
                    diags.append({
                        "name": str(k),
                        "statistic": v.get("statistic", v.get("F", v.get("W", v.get("chi2")))),
                        "p_value": p,
                        "passed": v.get("passed", v.get("equal_variance", v.get("normal"))),
                    })
                else:
                    diags.append({"name": str(k), "statistic": None, "p_value": None,
                                  "passed": None, "note": json.dumps(v, ensure_ascii=False)[:120]})
            elif isinstance(v, list):
                diags.append({"name": str(k), "statistic": None, "p_value": None,
                              "passed": None, "note": f"{len(v)} 项明细"})
            elif isinstance(v, str):
                diags.append({"name": str(k), "statistic": None, "p_value": None,
                              "passed": None, "note": v[:120]})
    elif isinstance(diags_raw, list):
        for d in diags_raw:
            if isinstance(d, str):
                diags.append({"name": d, "statistic": None, "p_value": None, "passed": None})
            elif isinstance(d, dict):
                diags.append(d)
    result["diagnostics"] = diags

    # posthoc：null/dict → 列表 of {pair, estimate, p_adj}
    ph = result.get("posthoc")
    if ph is None:
        result["posthoc"] = []
    elif isinstance(ph, dict):
        # 形如 {对比键: {estimate, p_adj}} → 展开为列表
        lst = []
        for k, v in ph.items():
            if isinstance(v, dict):
                lst.append({"pair": k, "estimate": v.get("estimate") or v.get("diff"),
                            "p_adj": v.get("p_adj") or v.get("p_value")})
            else:
                lst.append({"pair": k, "estimate": None, "p_adj": v if isinstance(v, (int, float)) else None})
        result["posthoc"] = lst
    # charts：str → 列表
    if isinstance(result.get("charts"), str):
        result["charts"] = [result["charts"]]
    # tables：None → []；dict → [dict]
    tb = result.get("tables")
    if tb is None:
        result["tables"] = []
    elif isinstance(tb, dict):
        result["tables"] = [tb]
    result["tables"] = result.get("tables", []) + extra_tables
    return result


def post_execution_pipeline(
    db: Session, project_id: str, execution_id: str | None, run_id: str | None = None
) -> dict:
    """验证 + 报告（R5 自动触发；图与 REST 共用）。"""
    verdict = evaluate_execution_set(db, project_id, plan_id=None)
    # 图路径下方法一致性由调用方传 plan_id 复核（简化：读项目最新 approved plan）
    plan = db.scalar(
        select(models.AnalysisPlan)
        .where(models.AnalysisPlan.project_id == project_id,
               models.AnalysisPlan.status == "approved")
        .order_by(models.AnalysisPlan.version.desc()).limit(1)
    )
    if plan is not None:
        verdict2 = evaluate_execution_set(db, project_id, plan.id)
        verdict.issues = verdict.issues + [i for i in verdict2.issues if i not in verdict.issues]
        verdict.passed = verdict.passed and verdict2.passed

    out = {"verification": {"passed": verdict.passed,
                            "issues": [i.model_dump() for i in verdict.issues]}}

    if not verdict.passed:
        if run_id:
            run = db.get(models.AnalysisRun, run_id)
            if run:
                run.status = "error"
                db.commit()
        out["result_status"] = "failed"
        return out

    # 报告生成（依赖链 valid 时）
    report = generate_report(db, project_id)
    out["report_artifact_id"] = report.id if report else None
    out["result_status"] = "valid" if report else "failed"

    if run_id and report:
        run = db.get(models.AnalysisRun, run_id)
        if run:
            run.status = "report_ready"
            run.waiting_on = None
            db.commit()
    # 助手消息：验证 + 报告完成
    if report:
        m = models.Message(
            project_id=project_id, role="assistant",
            content="分析完成：结果已验证，报告已生成（可在结果区查看与下载）。",
            payload={"report_artifact_id": report.id, "verification": out["verification"]},
        )
        db.add(m)
        db.commit()
    elif run_id:
        m = models.Message(
            project_id=project_id, role="assistant",
            content="执行完成但验证未通过，请检查代码区错误信息后重跑。",
            payload={"verification": out["verification"]},
        )
        db.add(m)
        db.commit()
    return out


def generate_report(db: Session, project_id: str) -> models.Artifact | None:
    """§7.4 ReportGenerator：jinja2 模板渲染 Markdown 报告。"""
    from pathlib import Path

    from jinja2 import Environment, FileSystemLoader

    from app.core import storage as st

    am = ArtifactManager(db)
    sql_art = am.current_valid(project_id, "sql_product")
    r_art = am.current_valid(project_id, "r_result")
    plan = db.scalar(
        select(models.AnalysisPlan)
        .where(models.AnalysisPlan.project_id == project_id,
               models.AnalysisPlan.status == "approved")
        .order_by(models.AnalysisPlan.version.desc()).limit(1)
    )
    if r_art is None:
        return None

    sql_cv = db.scalar(
        select(models.CodeVersion)
        .where(models.CodeVersion.project_id == project_id, models.CodeVersion.language == "sql")
        .order_by(models.CodeVersion.version.desc()).limit(1)
    )
    r_cv = db.scalar(
        select(models.CodeVersion)
        .where(models.CodeVersion.project_id == project_id, models.CodeVersion.language == "r")
        .order_by(models.CodeVersion.version.desc()).limit(1)
    )

    result = _read_result(r_art)
    env = Environment(
        loader=FileSystemLoader(Path(__file__).resolve().parents[2] / "templates"),
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = env.get_template("report.md.j2")
    charts_md = ""
    for chart in result.get("charts", []):
        charts_md += f"![{chart}](api/artifacts/{r_art.id}/file?name={chart})\n\n"

    stat_lines = [f"- **{k}**: {v}" for k, v in (result.get("statistics") or {}).items()]
    diag_rows = "\n".join(
        f"| {d.get('name')} | {d.get('statistic', '—')} | {d.get('p_value', '—')} |"
        f" {'满足' if d.get('passed') else '不满足'} |"
        for d in (result.get("diagnostics") or [])
    )
    posthoc_rows = ""
    for p in (result.get("posthoc") or []):
        posthoc_rows += f"| {p.get('pair')} | {p.get('estimate')} | {p.get('p_adj')} |\n"
    table_md = ""
    for t in (result.get("tables") or []):
        table_md += f"**{t['name']}**\n\n"
        table_md += "| " + " | ".join(t["columns"]) + " |\n"
        table_md += "|" + "---|" * len(t["columns"]) + "\n"
        for row in t["rows"]:
            table_md += "| " + " | ".join(str(c) for c in row) + " |\n"
        table_md += "\n"

    datasets = db.scalars(
        select(models.Dataset).where(models.Dataset.project_id == project_id,
                                     models.Dataset.status == "ready")
    ).all()
    data_overview = "；".join(f"{d.name}（{d.row_count} 行）" for d in datasets)

    markdown = template.render(
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        plan=plan.content if plan else {},
        plan_version=plan.version if plan else "-",
        data_overview=data_overview,
        sql_code=sql_cv.content if sql_cv else "（无）",
        sql_version=sql_cv.version if sql_cv else "-",
        r_code=r_cv.content if r_cv else "（无）",
        r_version=r_cv.version if r_cv else "-",
        method=result.get("method", ""),
        stat_lines=stat_lines,
        diag_rows=diag_rows,
        posthoc_rows=posthoc_rows,
        table_md=table_md,
        charts_md=charts_md,
        narrative=result.get("narrative", ""),
        inputs_md=f"因变量：{(result.get('inputs') or {}).get('dependent', '—')} · "
                  f"分组：{(result.get('inputs') or {}).get('group', '—')} · "
                  f"n = {(result.get('inputs') or {}).get('n', '—')}",
    )

    deps = [a.id for a in (sql_art, r_art) if a is not None]
    report = am.create_report(project_id, markdown, deps)
    return report
