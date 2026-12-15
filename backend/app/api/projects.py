"""项目端点（§9.1：列表/创建/详情/删除）。删除为级联硬删（DB ondelete=CASCADE + 存储目录清理）。"""
import shutil

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import get_current_user, owned_project
from app.core.storage import artifact_dir, dataset_dir, exec_dir
from app.db import models
from app.db.base import get_db
from app.schemas.projects import (
    ArtifactPointer,
    DatasetBrief,
    ProjectCreate,
    ProjectDetail,
    ProjectListOut,
    ProjectOut,
    RunBrief,
)

router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.get("", response_model=ProjectListOut)
def list_projects(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectListOut:
    where = (models.Project.user_id == user.id) & (models.Project.status != "deleted") & (models.Project.status != "learning_internal")
    total = db.scalar(select(func.count()).select_from(models.Project).where(where)) or 0
    rows = db.scalars(
        select(models.Project)
        .where(where)
        .order_by(models.Project.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return ProjectListOut(
        items=[ProjectOut.model_validate(p) for p in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=ProjectOut, status_code=201)
def create_project(
    body: ProjectCreate,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectOut:
    project = models.Project(user_id=user.id, name=body.name, description=body.description)
    db.add(project)
    db.commit()
    db.refresh(project)
    return ProjectOut.model_validate(project)


def _current_artifact_pointers(db: Session, project_id: str) -> list[ArtifactPointer]:
    """按 kind 取最新 valid 产物（§5.1 当前结果指针，不落库、查询时推导）。"""
    rows = db.execute(
        select(models.Artifact.kind, models.Artifact.id, models.Artifact.status, models.Artifact.produced_at)
        .where(models.Artifact.project_id == project_id, models.Artifact.status == "valid")
        .order_by(models.Artifact.kind, models.Artifact.produced_at.desc())
    ).all()
    latest: dict[str, ArtifactPointer] = {}
    for kind, aid, status, produced_at in rows:
        if kind not in latest:
            latest[kind] = ArtifactPointer(kind=kind, id=aid, status=status, produced_at=produced_at)
    return list(latest.values())


@router.get("/{pid}", response_model=ProjectDetail)
def get_project(
    project: models.Project = Depends(owned_project),
    db: Session = Depends(get_db),
) -> ProjectDetail:
    datasets = db.scalars(
        select(models.Dataset).where(models.Dataset.project_id == project.id).order_by(models.Dataset.created_at)
    ).all()
    run = db.scalar(
        select(models.AnalysisRun)
        .where(models.AnalysisRun.project_id == project.id)
        .order_by(models.AnalysisRun.updated_at.desc())
        .limit(1)
    )
    return ProjectDetail(
        **ProjectOut.model_validate(project).model_dump(),
        datasets=[DatasetBrief.model_validate(d) for d in datasets],
        current_run=(
            RunBrief(
                id=run.id, status=run.status, waiting_on=run.waiting_on, updated_at=run.updated_at
            )
            if run
            else None
        ),
        artifacts=_current_artifact_pointers(db, project.id),
    )


@router.delete("/{pid}", status_code=204)
def delete_project(
    project: models.Project = Depends(owned_project),
    db: Session = Depends(get_db),
) -> None:
    """级联删除：DB 行（ondelete=CASCADE）；存储目录先收集 id，删库后再清（§9.1）。"""
    ds_ids = db.scalars(select(models.Dataset.id).where(models.Dataset.project_id == project.id)).all()
    ex_ids = db.scalars(select(models.Execution.id).where(models.Execution.project_id == project.id)).all()
    ar_ids = db.scalars(select(models.Artifact.id).where(models.Artifact.project_id == project.id)).all()
    db.delete(project)  # DB 级联清空全部子表
    db.commit()
    for did in ds_ids:
        shutil.rmtree(dataset_dir(did), ignore_errors=True)
    for eid in ex_ids:
        shutil.rmtree(exec_dir(eid), ignore_errors=True)
    for aid in ar_ids:
        shutil.rmtree(artifact_dir(aid), ignore_errors=True)


@router.patch("/{pid}", response_model=ProjectOut)
def rename_project(body: ProjectCreate, project: models.Project = Depends(owned_project), db: Session = Depends(get_db)):
    project.name = body.name.strip()
    if not project.name:
        from app.core.errors import AppError
        raise AppError(400, "VALIDATION", "主题名称不能为空")
    project.description = body.description
    db.commit()
    return ProjectOut.model_validate(project)
