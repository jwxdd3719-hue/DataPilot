"""消息与运行 API（§9.1）：

- GET  /api/projects/{pid}/messages            消息列表（含 payload）
- POST /api/projects/{pid}/messages {content}  发起任务/追问/回答澄清 → {run_id}
- GET  /api/projects/{pid}/runs/current        {status, waiting_on, ...}
- POST /api/runs/{rid}/cancel                  取消执行中的 run
"""
import threading

from fastapi import APIRouter, Depends
from langgraph.types import Command
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NOT_FOUND, RUN_CONFLICT, AppError
from app.core.security import get_current_user
from app.db import models
from app.db.base import get_db
from app.services import invalidation

router = APIRouter(prefix="/api", tags=["messages"])


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=8000)


def _own_project(db: Session, user: models.User, pid: str) -> models.Project:
    project = db.get(models.Project, pid)
    if project is None or project.user_id != user.id:
        raise AppError(404, NOT_FOUND, "项目不存在")
    return project


def _get_graph():
    from app.agents.graph import build_graph

    return build_graph()


def _run_graph_thread(run_id: str) -> None:
    """后台线程驱动图（同步节点；Thread 供 uvicorn 部署模型用）。"""
    try:
        graph = _get_graph()
        graph.invoke(None, config={"configurable": {"thread_id": run_id}})
    except Exception:  # noqa: BLE001 —— 图内节点已自行落库错误；此处兜底标记
        import logging

        logging.getLogger(__name__).exception("run %s graph thread crashed", run_id)
        from app.db.base import SessionLocal

        with SessionLocal() as s:
            run = s.get(models.AnalysisRun, run_id)
            if run and run.status not in ("report_ready", "cancelled", "superseded", "error"):
                run.status = "error"
                s.commit()


@router.get("/projects/{pid}/messages")
def list_messages(
    pid: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    _own_project(db, user, pid)
    rows = db.scalars(
        select(models.Message).where(models.Message.project_id == pid).order_by(models.Message.created_at)
    ).all()
    return [
        {"id": m.id, "role": m.role, "content": m.content, "payload": m.payload,
         "created_at": m.created_at}
        for m in rows
    ]


@router.post("/projects/{pid}/messages", status_code=201)
def send_message(
    pid: str, body: MessageIn,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """发起任务 / 追问 / 回答澄清。同一项目同时最多一个非终态 run（409）。"""
    project = _own_project(db, user, pid)

    m = models.Message(project_id=pid, role="user", content=body.content)
    db.add(m)
    db.commit()

    # 活跃 run：澄清回答 → resume；否则拒绝并发（§5.1 约束）
    active = db.scalar(
        select(models.AnalysisRun)
        .where(models.AnalysisRun.project_id == pid,
               models.AnalysisRun.status.in_(
                   ["routing", "awaiting_approval", "executing", "evaluating"]))
        .order_by(models.AnalysisRun.updated_at.desc()).limit(1)
    )
    if active is not None and active.waiting_on and active.waiting_on.get("type") == "clarify":
        # AC-11：澄清回答 → resume 图（把回答并入 user_message 重新规划）
        graph = _get_graph()
        graph.invoke(
            Command(resume={"action": "clarify_answer", "answer": body.content}),
            config={"configurable": {"thread_id": active.id}},
        )
        db.refresh(active)
        return {"run_id": active.id, "resumed": True}

    if active is not None:
        raise AppError(409, RUN_CONFLICT, "当前已有进行中的任务，请等待完成或先取消")

    run = models.AnalysisRun(
        project_id=pid, thread_id="pending", status="routing", input_message_id=m.id
    )
    db.add(run)
    db.flush()
    run.thread_id = run.id
    db.commit()

    graph = _get_graph()
    init_state = {
        "run_id": run.id, "project_id": pid, "user_id": user.id,
        "user_message": body.content,
    }
    threading.Thread(
        target=_drive, args=(graph, init_state, run.id), daemon=True
    ).start()
    return {"run_id": run.id, "resumed": False}


def _drive(graph, init_state, run_id):
    try:
        graph.invoke(init_state, config={"configurable": {"thread_id": run_id}})
    except Exception:  # noqa: BLE001
        import logging

        logging.getLogger(__name__).exception("run %s crashed", run_id)
        from app.db.base import SessionLocal

        with SessionLocal() as s:
            r = s.get(models.AnalysisRun, run_id)
            if r and r.status not in ("report_ready", "cancelled", "superseded"):
                r.status = "error"
                s.commit()


@router.get("/projects/{pid}/runs/current")
def current_run(
    pid: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _own_project(db, user, pid)
    run = db.scalar(
        select(models.AnalysisRun)
        .where(models.AnalysisRun.project_id == pid)
        .order_by(models.AnalysisRun.updated_at.desc()).limit(1)
    )
    if run is None:
        return {"run": None}
    return {
        "run": {
            "id": run.id, "status": run.status, "waiting_on": run.waiting_on,
            "updated_at": run.updated_at, "created_at": run.created_at,
        }
    }


@router.post("/runs/{rid}/cancel")
def cancel_run(
    rid: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    run = db.scalar(
        select(models.AnalysisRun)
        .join(models.Project, models.AnalysisRun.project_id == models.Project.id)
        .where(models.AnalysisRun.id == rid)
    )
    if run is None or run.project.user_id != user.id:
        raise AppError(404, NOT_FOUND, "运行不存在")
    if run.status in ("report_ready", "cancelled", "error", "superseded"):
        return {"status": run.status, "note": "运行已结束"}
    run.status = "cancelled"
    db.commit()
    # 关联 plan 一并取消（若在等待确认）
    plan_id = (run.waiting_on or {}).get("plan_id")
    if plan_id:
        plan = db.get(models.AnalysisPlan, plan_id)
        if plan and plan.status == "awaiting_approval":
            plan.status = "cancelled"
            db.commit()
    return {"status": "cancelled"}
