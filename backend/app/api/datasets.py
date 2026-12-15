"""数据集端点（§9.1）：上传（multipart，XLSX 多 sheet）、列表、详情、预览分页、删除。

- 上传后画像在后台线程执行（datasets.status: processing → ready/failed，前端轮询）
- 删除 = R7：下游产物标记 stale + 原文件软删除（§6.2；失效引擎 M2 接入，此处预留钩子）
"""
import logging
import re
import shutil
import threading

import pandas as pd
from fastapi import APIRouter, Depends, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.core.errors import NOT_FOUND, UPLOAD_TOO_LARGE, VALIDATION, AppError
from app.core.security import get_current_user, owned_project
from app.core.storage import dataset_dir, relpath
from app.db import models
from app.db.base import get_db
from app.schemas.datasets import DatasetDetail, DatasetOut, PreviewPage, UploadResult
from app.services import profiler

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["datasets"])

_SAFE_NAME = re.compile(r"[^\w\u4e00-\u9fff.-]")


def _safe_sheet_name(name: str) -> str:
    return _SAFE_NAME.sub("_", str(name).strip())[:50] or "sheet"


def _get_dataset(db: Session, project: models.Project, dataset_id: str) -> models.Dataset:
    ds = db.get(models.Dataset, dataset_id)
    if ds is None or ds.project_id != project.id:
        raise AppError(404, NOT_FOUND, "数据集不存在")
    return ds


def _profile_in_background(dataset_id: str) -> None:
    """后台线程：读原文件 → 规整 + 画像 → 写 clean.parquet → 更新行（独立会话）。"""
    from app.core.storage import abspath
    from app.db.base import SessionLocal

    with SessionLocal() as db:
        ds = db.get(models.Dataset, dataset_id)
        if ds is None:
            return
        try:
            df, profile = profiler.process_dataset_file(ds.id, abspath(ds.storage_path), ds.format or "csv")
            clean = dataset_dir(ds.id) / "clean.parquet"
            profiler.write_parquet(df, clean)
            ds.parquet_path = relpath(clean)
            ds.row_count = profile["row_count"]
            ds.columns = {"names": list(df.columns), "types": {c: t for c, t in zip(
                df.columns, (p["type"] for p in profile["columns"]))}}
            ds.profile = profile
            ds.status = "ready"
            db.commit()
            logger.info("dataset %s profiled: %s rows", ds.id, profile["row_count"])
        except Exception:  # noqa: BLE001 —— 画像失败标记 failed，保留文件供排查
            ds.status = "failed"
            db.commit()
            logger.exception("dataset %s profiling failed", ds.id)


@router.post("/projects/{pid}/datasets", response_model=UploadResult, status_code=201)
def upload_dataset(
    pid: str,
    file: UploadFile,
    project: models.Project = Depends(owned_project),
    db: Session = Depends(get_db),
) -> UploadResult:
    # 大小限制（§7.3：MAX_UPLOAD_MB）
    data = file.file.read()
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise AppError(413, UPLOAD_TOO_LARGE, f"文件超过 {settings.max_upload_mb}MB 上限")

    filename = file.filename or "upload"
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ("csv", "xlsx"):
        raise AppError(400, VALIDATION, "仅支持 CSV / XLSX")

    base = filename.rsplit(".", 1)[0]
    base = _SAFE_NAME.sub("_", base)[:50] or "dataset"

    created: list[models.Dataset] = []
    skipped: list[str] = []

    if ext == "csv":
        ds = models.Dataset(
            project_id=project.id, name=base, original_filename=filename,
            storage_path="pending", format="csv", status="processing",
        )
        db.add(ds)
        db.flush()
        target = dataset_dir(ds.id) / "original.csv"
        target.write_bytes(data)
        ds.storage_path = relpath(target)
        db.commit()
        created.append(ds)
    else:
        # XLSX：每个 sheet 一个 dataset（§7.3）
        import io

        try:
            sheets = pd.read_excel(io.BytesIO(data), sheet_name=None)
        except Exception as e:  # noqa: BLE001
            raise AppError(400, VALIDATION, f"Excel 文件解析失败：{e}")
        if not sheets:
            raise AppError(400, VALIDATION, "Excel 文件不含任何工作表")
        valid_sheets = [
            (sn, df) for sn, df in sheets.items() if not (df.empty or df.dropna(how="all").empty)
        ]
        valid_keys = {id(df) for _, df in valid_sheets}
        for sheet_name, _df in sheets.items():
            if id(_df) not in valid_keys:
                skipped.append(str(sheet_name))
        for sheet_name, _df in valid_sheets:
            name = f"{base}_{_safe_sheet_name(sheet_name)}" if len(valid_sheets) > 1 else base
            ds = models.Dataset(
                project_id=project.id, name=name, original_filename=filename,
                storage_path="pending", format="xlsx", status="processing",
            )
            db.add(ds)
            db.flush()
            # 单独存该 sheet 的副本（原文件不拆，干净隔离）
            target = dataset_dir(ds.id) / "original.xlsx"
            _df.to_excel(target, index=False, sheet_name=str(sheet_name)[:31])
            ds.storage_path = relpath(target)
            db.commit()
            created.append(ds)

    # 后台画像（不阻塞响应）
    for ds in created:
        threading.Thread(target=_profile_in_background, args=(ds.id,), daemon=True).start()

    return UploadResult(datasets=[DatasetOut.model_validate(d) for d in created], skipped_sheets=skipped)


@router.get("/projects/{pid}/datasets", response_model=list[DatasetOut])
def list_datasets(
    pid: str,
    project: models.Project = Depends(owned_project),
    db: Session = Depends(get_db),
) -> list[DatasetOut]:
    rows = db.scalars(
        select(models.Dataset).where(models.Dataset.project_id == project.id).order_by(models.Dataset.created_at)
    ).all()
    return [DatasetOut.model_validate(d) for d in rows]


@router.get("/datasets/{dataset_id}", response_model=DatasetDetail)
def get_dataset(
    dataset_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DatasetDetail:
    ds, _project = _resolve_user_dataset(dataset_id, user.id, db)
    d = DatasetDetail.model_validate(ds)
    if ds.columns and isinstance(ds.columns, dict):
        d.columns = ds.columns
    return d


def _resolve_user_dataset(
    dataset_id: str, token_payload: str, db: Session
) -> tuple[models.Dataset, models.Project]:
    """dataset 归属链校验（dataset → project → user）。返回 (dataset, project)。"""
    row = db.execute(
        select(models.Dataset, models.Project)
        .join(models.Project, models.Dataset.project_id == models.Project.id)
        .where(models.Dataset.id == dataset_id)
    ).first()
    if row is None or row[1].user_id != token_payload:
        raise AppError(404, NOT_FOUND, "数据集不存在")
    return row[0], row[1]


@router.get("/datasets/{dataset_id}/preview", response_model=PreviewPage)
def preview_dataset(
    dataset_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PreviewPage:
    ds, _project = _resolve_user_dataset(dataset_id, user.id, db)
    if ds.status != "ready" or not ds.parquet_path:
        raise AppError(400, VALIDATION, f"数据集尚未就绪（当前状态：{ds.status}）")
    from app.core.storage import abspath

    rows, columns, total = profiler.read_parquet_rows(abspath(ds.parquet_path), page, page_size)
    return PreviewPage(columns=columns, rows=rows, total=total, page=page, page_size=page_size)


@router.delete("/datasets/{dataset_id}", status_code=204)
def delete_dataset(
    dataset_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """R7 软删除：文件移入 deleted/，下游失效由 InvalidationEngine 完成（§6.2）。"""
    ds, project = _resolve_user_dataset(dataset_id, user.id, db)
    from app.core.storage import abspath, storage_root

    src = abspath(ds.storage_path)
    deleted_dir = storage_root() / "deleted" / ds.id
    deleted_dir.mkdir(parents=True, exist_ok=True)
    if src.exists():
        shutil.move(str(src), str(deleted_dir / src.name))
    if ds.parquet_path:
        pq = abspath(ds.parquet_path)
        if pq.exists():
            shutil.move(str(pq), str(deleted_dir / pq.name))
    ds.status = "deleted"
    ds.storage_path = f"deleted/{ds.id}/{src.name}"
    db.commit()
    # R7：下游失效（§6.2）
    from app.services.invalidation import invalidate_for_dataset_delete

    stale = invalidate_for_dataset_delete(db, project.id, ds.name)
    if stale:
        db.commit()
