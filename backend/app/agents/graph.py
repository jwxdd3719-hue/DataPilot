"""LangGraph 图定义（§8.3）。

START → intent_router
  ├─ knowledge_qa → qa_answer → END（AC-04/05，不执行代码）
  └─ data_analysis → stat_method → plan_generator
        ├─ missing_info 非空 → clarify_user（interrupt 等 AC-11 回答）→ 回 stat_method
        └─ 完整 → plan_gate（interrupt：plan_approval，§8.5 由 REST resume）
              approve → tool_router（最短路径：只走需要的分支，AC-01~03）
                ├─ sql+statistics+r → sql_codegen → sql_exec → r_codegen → r_exec
                ├─ 仅 r → r_codegen → r_exec
                └─ 仅 sql → sql_codegen → sql_exec
              → evaluator →（通过）report_generator → END（report_ready）
                         →（失败/契约不过）END（error，引导代码区编辑重跑）

checkpoint：PostgresSaver（独立库 datapilot_ckpt），thread_id = run_id（D1 双路径分工）。
"""
from __future__ import annotations

import logging

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.agents import nodes
from app.agents.state import AnalysisState
from app.config import settings

logger = logging.getLogger(__name__)

def _psycopg_url(db_name: str = "datapilot_ckpt") -> str:
    """SQLAlchemy URL → psycopg 纯 libpq URI（postgresql://…/库名）。"""
    dialect_part = settings.database_url.split("://", 1)[1]  # user:pass@host:port/db
    return "postgresql://" + dialect_part.rsplit("/", 1)[0] + "/" + db_name


CHECKPOINT_DB_URL = _psycopg_url()


def route_intent(state) -> str:
    return "qa_answer" if state.get("task_type") == "knowledge_qa" else "stat_method"


def route_after_plan(state) -> str:
    if state.get("clarify_question"):
        return "clarify_user"  # AC-11：缺关键信息 → 澄清
    return "plan_gate"


def route_after_clarify(state) -> str:
    # interrupt 恢复（用户已回答，node 内已并入 user_message）→ 重新规划
    return "stat_method"


def route_tools(state) -> str:
    sql = "sql" in (state.get("selected_tools") or [])
    r = "r" in (state.get("selected_tools") or [])
    if sql:
        return "sql_codegen"
    if r:
        return "r_codegen"
    return "evaluator"


def route_after_sql(state) -> str:
    if state.get("execution_status") in ("failed", "timeout"):
        return "end_or_report"
    return "r_codegen" if "r" in (state.get("selected_tools") or []) else "evaluator"


def route_after_eval(state) -> str:
    ev = state.get("evaluation") or {}
    exec_status = state.get("execution_status")
    exec_ok = exec_status not in ("failed", "timeout")
    # 执行失败（sql/r 任一失败）→ 直 END，run 落 error 终态（不悬挂在 evaluating）
    if not exec_ok:
        return "end_or_report"
    return "report_generator" if ev.get("passed") else "end_or_report"


def node_end_or_report(state) -> dict:
    """evaluator → END 分支的终态落库（error 而非悬挂 evaluating）。"""
    ev = state.get("evaluation") or {}
    exec_status = state.get("execution_status")
    if state.get("resume_action") == "cancel":
        return {}
    if exec_status in ("failed", "timeout") or not ev.get("passed"):
        from app.db.base import SessionLocal
        from app.db import models as m

        with SessionLocal() as db:
            run = db.get(m.AnalysisRun, state["run_id"])
            if run and run.status not in ("report_ready", "cancelled", "superseded"):
                run.status = "error"
                run.waiting_on = None
                db.commit()
        msg_content = (
            "执行失败，请检查代码区错误信息后修正重跑。" if exec_status in ("failed", "timeout")
            else "验证未通过（数值与结果产物不一致或诊断缺失），请检查后重跑。"
        )
        from app.db.base import SessionLocal as SL
        from app.db import models as m2

        with SL() as db:
            db.add(m2.Message(project_id=state["project_id"], role="assistant",
                              content=msg_content, payload={"verification": ev}))
            db.commit()
    return {}


def node_plan_gate(state) -> dict:
    """计划确认门槛（FR-002/AC-08）。interrupt 直到 REST 端点 resume（approve/modify）。"""
    action = interrupt({"type": "plan_approval", "plan_id": state.get("plan_id")})
    act = action.get("action") if isinstance(action, dict) else action
    if act == "modify":
        # REST 已创建 plan v+1（DB 最新）；回到 plan_generator 重新展示并再确认
        return {"resume_action": "modify", "clarify_question": None}
    if act == "approve":
        return {"resume_action": "approve"}
    return {"resume_action": "cancel"}


def route_after_gate(state) -> str:
    act = state.get("resume_action")
    if act == "approve":
        return "tool_router"
    if act == "modify":
        return "plan_generator"  # 画新卡（基于 DB 最新 plan_version）
    return END  # cancel / 其他 → 结束（run 由 REST 标 cancelled）


def route_generator(state) -> str:
    # modify 分支重新生成计划后：等待再次确认
    return "plan_gate"


_graph = None


def build_graph():
    global _graph
    if _graph is not None:
        return _graph

    g: StateGraph = StateGraph(AnalysisState)

    g.add_node("intent_router", nodes.node_intent_router)
    g.add_node("qa_answer", nodes.node_qa_answer)
    g.add_node("stat_method", nodes.node_stat_method)
    g.add_node("plan_generator", nodes.node_plan_generator)
    g.add_node("clarify_user", nodes.node_clarify_user)
    g.add_node("plan_gate", node_plan_gate)
    g.add_node("sql_codegen", nodes.node_sql_codegen)
    g.add_node("sql_exec", nodes.node_sql_exec)
    g.add_node("r_codegen", nodes.node_r_codegen)
    g.add_node("r_exec", nodes.node_r_exec)
    g.add_node("evaluator", nodes.node_evaluator)
    g.add_node("report_generator", _report_node)
    g.add_node("tool_router", lambda s: {})  # 纯路由占位

    g.add_edge(START, "intent_router")
    g.add_conditional_edges("intent_router", route_intent,
                            {"qa_answer": "qa_answer", "stat_method": "stat_method"})
    g.add_edge("qa_answer", END)
    g.add_edge("stat_method", "plan_generator")
    g.add_conditional_edges("plan_generator", route_after_plan,
                            {"clarify_user": "clarify_user", "plan_gate": "plan_gate"})
    g.add_conditional_edges("clarify_user", route_after_clarify,
                            {"stat_method": "stat_method"})
    g.add_conditional_edges("plan_gate", route_after_gate,
                            {"tool_router": "tool_router", "plan_generator": "plan_generator", END: END})
    g.add_conditional_edges("tool_router", route_tools,
                            {"sql_codegen": "sql_codegen", "r_codegen": "r_codegen", "evaluator": "evaluator"})
    g.add_edge("sql_codegen", "sql_exec")
    g.add_conditional_edges("sql_exec", route_after_sql,
                            {"r_codegen": "r_codegen", "evaluator": "evaluator",
                             "end_or_report": "end_or_report"})
    g.add_edge("r_codegen", "r_exec")
    g.add_edge("r_exec", "evaluator")
    g.add_node("end_or_report", node_end_or_report)  # 失败/验证不过时的终态落库节点
    g.add_conditional_edges("evaluator", route_after_eval,
                            {"report_generator": "report_generator", "end_or_report": "end_or_report"})
    g.add_edge("end_or_report", END)
    g.add_edge("report_generator", END)

    import psycopg

    checkpointer = PostgresSaver(psycopg.connect(CHECKPOINT_DB_URL, autocommit=True))
    checkpointer.setup()  # 幂等建表

    _graph = g.compile(checkpointer=checkpointer)
    return _graph


def _report_node(state) -> dict:
    from app.db.base import SessionLocal
    from app.services.pipeline import post_execution_pipeline

    with SessionLocal() as db:
        result = post_execution_pipeline(db, state["project_id"], None, run_id=state["run_id"])
        return {"result_status": result.get("result_status", "valid")}
