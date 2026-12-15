"""幂等 seed：建表（create_all）+ 演示账号/项目/数据集（D-003、D-013）。"""
import logging
import shutil

from sqlalchemy import select

from app.config import settings
from app.core.security import hash_password
from app.core.storage import dataset_dir, relpath
from app.db import models
from app.db.base import Base, SessionLocal, engine

logger = logging.getLogger(__name__)

DEMO_EMAIL = "demo@datapilot.local"
DEMO_PASSWORD = "demo123456"
DEMO_PROJECT_NAME = "销售数据演示项目"


def _seed_csv_path():
    from pathlib import Path

    return Path(__file__).resolve().parents[2] / "seed_data" / "sales_data.csv"


def ensure_database_ready() -> None:
    """应用启动入口：建表 + seed，均幂等（开发文档 §3：不引入 Alembic）。"""
    Base.metadata.create_all(engine)
    from app.db.migrate_v12 import migrate
    migrate()
    from app.db.migrate_v15 import migrate as migrate_v15
    migrate_v15()
    from app.services.knowledge import seed_knowledge
    with SessionLocal() as db:
        seed_knowledge(db);db.commit()
    if settings.teaching_mode:
        _seed_learning()
        return
    if _seed_demo():
        logger.info("seed: 演示数据已创建（%s / %s）", DEMO_EMAIL, DEMO_PROJECT_NAME)


def _seed_demo() -> bool:
    seed_csv = _seed_csv_path()
    if not seed_csv.exists():
        logger.warning("seed: 未找到 %s，跳过演示数据（先生成：python scripts/make_seed.py）", seed_csv)
        return False

    def _ensure_user(db) -> models.User:
        user = db.scalar(select(models.User).where(models.User.email == DEMO_EMAIL))
        if user is None:
            user = models.User(email=DEMO_EMAIL, password_hash=hash_password(DEMO_PASSWORD))
            db.add(user)
            db.flush()
        return user

    def _ensure_project(db, user) -> models.Project:
        project = db.scalar(
            select(models.Project)
            .where(models.Project.user_id == user.id, models.Project.status == "active")
            .order_by(models.Project.created_at)
            .limit(1)
        )
        if project is None:
            project = models.Project(
                user_id=user.id,
                name=DEMO_PROJECT_NAME,
                description="内置演示项目：地区销售数据 golden path（上传 → 计划 → SQL → R → 报告）",
            )
            db.add(project)
            db.flush()
        return project

    def _ensure_dataset(db, project) -> str | None:
        ds = db.scalar(
            select(models.Dataset)
            .where(models.Dataset.project_id == project.id, models.Dataset.name == "sales_data")
            .order_by(models.Dataset.created_at)
            .limit(1)
        )
        if ds is not None:
            return None  # 已存在（含 ready），不重建
        ds = models.Dataset(
            project_id=project.id,
            name="sales_data",
            original_filename="sales_data.csv",
            storage_path="pending",
            format="csv",
            status="processing",  # 创建后立即补画像
        )
        db.add(ds)
        db.flush()
        target = dataset_dir(ds.id) / "original.csv"
        shutil.copyfile(seed_csv, target)
        ds.storage_path = relpath(target)
        db.commit()
        return ds.id

    dataset_id: str | None
    with SessionLocal() as db:
        user = _ensure_user(db)
        project = _ensure_project(db, user)
        dataset_id = _ensure_dataset(db, project)
        if dataset_id is None:
            return False

    # 后台补画像（M1 起数据集创建后立即画像）
    from app.api.datasets import _profile_in_background

    _profile_in_background(dataset_id)
    return True


def _seed_learning():
    with SessionLocal() as db:
        user = db.scalar(select(models.User).where(models.User.email == DEMO_EMAIL))
        if user is None:
            user = models.User(email=DEMO_EMAIL, password_hash=hash_password(DEMO_PASSWORD))
            db.add(user)
            db.flush()
        from app.services.conversations import ensure_conversation
        ensure_conversation(db,user)
        db.commit()
