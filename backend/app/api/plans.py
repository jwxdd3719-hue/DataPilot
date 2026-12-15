"""计划确认 API（§8.5 人机交互）：

- GET   /api/projects/{pid}/plans          版本列表
- GET   /api/plans/{plan_id}               详情
- POST  /api/plans/{plan_id}/approve       确认（resume approve）→ 开始执行
- POST  /api/plans/{plan_id}/modify        修改 → v+1 重新待确认（resume modify）
- POST  /api/plans/{plan_id}/cancel        取消（不 resume；run 标 cancelled）
"""
import threading

from fastapi import APIRouter, Depends
from langgraph.types import Command
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NOT_FOUND, PLAN_NOT_CONFIRMABLE, AppError
from app.core.security import get_current_user
from app.db import models
from app.db.base import get_db
from app.services import invalidation

router = APIRouter(prefix="/api", tags=["plans"])


class PlanModifyIn(BaseModel):
    changes: dict  # 附录 A 任意字段子集（research_question / key_variables / statistical_method...）


def _owned_plan(plan_id: str, user: models.User, db: Session):
    row = db.execute(
        select(models.AnalysisPlan, models.Project)
        .join(models.Project, models.AnalysisPlan.project_id == models.Project.id)
        .where(models.AnalysisPlan.id == plan_id)
    ).first()
    if row is None or row[1].user_id != user.id:
        raise AppError(404, NOT_FOUND, "计划不存在")
    return row[0], row[1]


def _active_run(db: Session, project_id: str) -> models.AnalysisRun | None:
    return db.scalar(
        select(models.AnalysisRun)
        .where(models.AnalysisRun.project_id == project_id,
               models.AnalysisRun.status == "awaiting_approval")
        .order_by(models.AnalysisRun.updated_at.desc()).limit(1)
    )


@router.get("/projects/{pid}/plans")
def list_plans(
    pid: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    project = db.get(models.Project, pid)
    if project is None or project.user_id != user.id:
        raise AppError(404, NOT_FOUND, "项目不存在")
    rows = db.scalars(
        select(models.AnalysisPlan)
        .where(models.AnalysisPlan.project_id == pid)
        .order_by(models.AnalysisPlan.version)
    ).all()
    return [
        {"id": p.id, "version": p.version, "status": p.status, "source": p.source,
         "approved_at": p.approved_at, "created_at": p.created_at, "content": p.content}
        for p in rows
    ]


@router.get("/plans/{plan_id}")
def get_plan(
    plan_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    plan, _ = _owned_plan(plan_id, user, db)
    return {"id": plan.id, "version": plan.version, "status": plan.status,
            "source": plan.source, "approved_at": plan.approved_at,
            "created_at": plan.created_at, "content": plan.content}


def _drive_resume(graph, run_id: str, resume_value: dict):
    try:
        graph.invoke(Command(resume=resume_value), config={"configurable": {"thread_id": run_id}})
    except Exception:  # noqa: BLE001
        import logging

        logging.getLogger(__name__).exception("run %s resume crashed", run_id)
        from app.db.base import SessionLocal

        with SessionLocal() as s:
            r = s.get(models.AnalysisRun, run_id)
            if r and r.status not in ("report_ready", "cancelled", "superseded"):
                r.status = "error"
                s.commit()


@router.post("/plans/{plan_id}/approve")
def approve_plan(
    plan_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """AC-08：确认后才正式执行。"""
    plan, _ = _owned_plan(plan_id, user, db)
    if plan.status != "awaiting_approval":
        raise AppError(400, PLAN_NOT_CONFIRMABLE, f"计划当前状态（{plan.status}）不可确认")
    run = _active_run(db, plan.project_id)
    if run is None or (run.waiting_on or {}).get("plan_id") != plan.id:
        raise AppError(400, PLAN_NOT_CONFIRMABLE, "没有等待该计划确认的运行")

    plan.status = "approved"
    plan.approved_at = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    db.commit()

    from app.agents.graph import build_graph

    graph = build_graph()
    threading.Thread(
        target=_drive_resume, args=(graph, run.id, {"action": "approve"}), daemon=True
    ).start()
    return {"status": "approved", "run_id": run.id}


@router.post("/plans/{plan_id}/modify")
def modify_plan(
    plan_id: str, body: PlanModifyIn,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """AC-09/AC-12：修改 → 新版本 v+1 重新待确认。

    若原计划已批准（执行中变方法）→ R6 失效 + 旧 run superseded（AC-12）。
    """
    plan, project = _owned_plan(plan_id, user, db)
    if plan.status not in ("awaiting_approval", "approved"):
        raise AppError(400, PLAN_NOT_CONFIRMABLE, f"计划当前状态（{plan.status}）不可修改")

    was_approved = plan.status == "approved"
    new_content = {**plan.content, **body.changes}
    max_v = db.scalar(
        select(models.AnalysisPlan.version)
        .where(models.AnalysisPlan.project_id == plan.project_id)
        .order_by(models.AnalysisPlan.version.desc()).limit(1)
    ) or 0
    new_plan = models.AnalysisPlan(
        project_id=plan.project_id, version=max_v + 1, content=new_content,
        status="awaiting_approval", source="user_modified",
    )
    db.add(new_plan)
    if plan.status == "awaiting_approval":
        plan.status = "superseded"
    db.commit()

    if was_approved:
        # R6：旧产物链失效 + 终止活跃 run（D-001 superseded）
        invalidation.invalidate_for_plan_change(db, plan.project_id)
        m = models.Message(
            project_id=plan.project_id, role="assistant",
            content=f"研究目标/方法已实质变更（V{new_plan.version}），旧结果已标记过期；请确认新计划后重新执行。",
            payload={"plan_id": new_plan.id, "plan_version": new_plan.version},
        )
        db.add(m)
        db.commit()
        return {"status": "awaiting_approval", "plan_id": new_plan.id, "version": new_plan.version}

    # awaiting → resume 图走 modify 分支（重画卡）
    run = _active_run(db, plan.project_id)
    if run is not None:
        from app.agents.graph import build_graph

        graph = build_graph()
        threading.Thread(
            target=_drive_resume, args=(graph, run.id, {"action": "modify"}), daemon=True
        ).start()
    # 通知消息：新版本待确认
    m = models.Message(
        project_id=plan.project_id, role="assistant",
        content=f"计划已更新为 V{new_plan.version}，请确认后开始执行。",
        payload={"plan_id": new_plan.id, "plan_version": new_plan.version},
    )
    db.add(m)
    db.commit()
    return {"status": "awaiting_approval", "plan_id": new_plan.id, "version": new_plan.version}


@router.post("/projects/{pid}/reports/regenerate")
def regenerate_report(
    pid: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """重新生成报告（依赖链须全部 valid，否则 409 提示先重跑，§9.1）。"""
    project = db.get(models.Project, pid)
    if project is None or project.user_id != user.id:
        raise AppError(404, NOT_FOUND, "项目不存在")
    from sqlalchemy import select as _select

    from app.core.errors import DEPS_STALE
    from app.services.artifacts import ArtifactManager
    from app.services.pipeline import generate_report

    am = ArtifactManager(db)
    r_art = am.current_valid(pid, "r_result")
    if r_art is None:
        raise AppError(409, DEPS_STALE, "没有有效的 R 分析结果，请先运行 R")
    has_sql = db.scalar(
        _select(models.Artifact.id).where(
            models.Artifact.project_id == pid, models.Artifact.kind == "sql_product")
    )
    sql_valid = am.current_valid(pid, "sql_product")
    if has_sql is not None and sql_valid is None:
        raise AppError(409, DEPS_STALE, "SQL 产物已过期，请先重跑 SQL 与 R")
    report = generate_report(db, pid)
    db.commit()  # create_report 仅 flush；显式提交入库（D-038）
    return {"report_artifact_id": report.id if report else None}


@router.post("/plans/{plan_id}/cancel")
def cancel_plan(
    plan_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """AC-10：取消——不 resume 图（线程废弃），run 标 cancelled。"""
    plan, _ = _owned_plan(plan_id, user, db)
    if plan.status != "awaiting_approval":
        raise AppError(400, PLAN_NOT_CONFIRMABLE, f"计划当前状态（{plan.status}）不可取消")
    plan.status = "cancelled"
    db.commit()
    run = _active_run(db, plan.project_id)
    if run is not None:
        run.status = "cancelled"
        run.waiting_on = None
        db.commit()
    return {"status": "cancelled"}
