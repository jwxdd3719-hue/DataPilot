"""storage/ 目录路径约定（开发文档 §5.2）。所有路径均相对 STORAGE_DIR。"""
from pathlib import Path

from app.config import settings


_STORAGE_ROOT: Path | None = None


def storage_root() -> Path:
    """始终返回绝对路径（首次调用时锁定，保证进程内一致）。"""
    global _STORAGE_ROOT
    if _STORAGE_ROOT is None:
        _STORAGE_ROOT = Path(settings.storage_dir).resolve()
        _STORAGE_ROOT.mkdir(parents=True, exist_ok=True)
    return _STORAGE_ROOT


def dataset_dir(dataset_id: str) -> Path:
    p = storage_root() / "datasets" / dataset_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def exec_dir(execution_id: str) -> Path:
    p = storage_root() / "exec" / execution_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def artifact_dir(artifact_id: str) -> Path:
    p = storage_root() / "artifacts" / artifact_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def relpath(path: Path) -> str:
    """入库用相对路径（posix 风格，如 datasets/<id>/original.csv）。"""
    return path.resolve().relative_to(storage_root()).as_posix()


def abspath(rel: str) -> Path:
    """storage 相对路径 → 绝对路径（读取产物用）。"""
    return storage_root() / rel
