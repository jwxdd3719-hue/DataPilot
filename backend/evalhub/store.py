"""evalhub 表的连接、建表与写入入口。

engine 懒建，读 `settings.database_url`：pytest 在导入 app 之前把 DATABASE_URL 指向
datapilot_test，因此测试不会碰生产库；跑批复用同一个库，只是表名不同。
写入一律按 (suite, evidence_dir) 与 (run_id, case_id, variant, round) 幂等 upsert，
重复导入同一批证据不会长出新行。
"""
from __future__ import annotations

import re
import subprocess
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from evalhub import checks
from evalhub.models import EvalBase, EvalCheck, EvalRun, EvalRunItem

_engine = None
_SessionLocal: sessionmaker | None = None

REPO_ROOT = Path(__file__).resolve().parents[2]
TABLES = ("eval_runs", "eval_run_items", "eval_checks", "eval_scores", "eval_labels", "eval_alerts")


def engine():
    _sessionmaker()
    assert _engine is not None
    return _engine


def _sessionmaker() -> sessionmaker:
    global _engine, _SessionLocal
    if _SessionLocal is None:
        _engine = create_engine(settings.database_url, pool_pre_ping=True)
        _SessionLocal = sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False)
    return _SessionLocal


@contextmanager
def session() -> Iterator[Session]:
    with _sessionmaker()() as db:
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise


def reset_engine() -> None:
    """测试用：换库后重建 engine。"""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None


def existing_tables() -> list[str]:
    from sqlalchemy import inspect

    return sorted(name for name in inspect(engine()).get_table_names() if name in TABLES)


def _constraint_kinds() -> set[str] | None:
    """库里 `eval_checks.kind` 约束当前允许的取值；表不存在返回 None，约束不存在返回空集。"""
    from sqlalchemy import text

    with engine().connect() as conn:
        if not conn.execute(text(
            "select 1 from information_schema.tables where table_name='eval_checks'")).scalar():
            return None
        definition = conn.execute(text(
            "select pg_get_constraintdef(oid) from pg_constraint "
            "where conrelid='eval_checks'::regclass and conname='ck_eval_check_kind'")).scalar()
    return set(re.findall(r"'([a-z_]+)'", definition or ""))


def missing_check_kinds() -> list[str]:
    """登记在 `checks.KNOWN_KINDS` 里、但库里约束还不认的检查项——加了 kind 忘了对齐就是它。"""
    allowed = _constraint_kinds()
    return [] if allowed is None else [kind for kind in checks.KNOWN_KINDS if kind not in allowed]


def align_check_kinds() -> str:
    """把 `eval_checks.kind` 的取值约束对齐到当前 KNOWN_KINDS，返回动作说明。

    新增检查项只改 Python 里的常量：`create_all(checkfirst=True)` 见表已存在就不动约束，
    老库会在第一次写入新 kind 时才炸——真跑批上是付完钱才炸。所以对齐放在 `db init` 里显式做，
    只换约束、不删行、不碰数据。
    """
    from sqlalchemy import text

    allowed = _constraint_kinds()
    if allowed is None:
        return "表还没建，跳过（建表自带最新约束）"
    if set(checks.KNOWN_KINDS) == allowed:
        return "已一致"
    definition = "check (" + " or ".join(f"kind = '{kind}'" for kind in checks.KNOWN_KINDS) + ")"
    with engine().begin() as conn:
        conn.execute(text("alter table eval_checks drop constraint if exists ck_eval_check_kind"))
        conn.execute(text(f"alter table eval_checks add constraint ck_eval_check_kind {definition}"))
    return "约束已对齐" if allowed else "约束原本缺失，已补"


def init_db() -> dict:
    """建表 + 对齐检查项约束；只建缺失的，返回 `{"created": [...], "kinds": "对齐动作"}`。

    返回 dict 而不是表名清单：调用方要同时看见两件事，续跑/复算前漏看约束对齐就会静默少一步。
    不进 ensure_database_ready()。
    """
    before = set(existing_tables())
    EvalBase.metadata.create_all(engine(), checkfirst=True)
    return dict(created=[name for name in TABLES if name not in before], kinds=align_check_kinds())


def drop_db() -> None:
    EvalBase.metadata.drop_all(engine(), checkfirst=True)


def git_revision(cwd: Path | None = None) -> tuple[str | None, bool | None]:
    """(commit, dirty)；非 git 目录返回 (None, None)，不猜。"""
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=cwd or REPO_ROOT, capture_output=True, text=True, timeout=10)
        status = subprocess.run(["git", "status", "--porcelain"], cwd=cwd or REPO_ROOT, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None, None
    if commit.returncode != 0:
        return None, None
    return commit.stdout.strip()[:12], bool(status.stdout.strip())


def upsert_run(db: Session, *, suite: str, evidence_dir: str | Path = "", **fields) -> EvalRun:
    run = db.scalar(select(EvalRun).where(EvalRun.suite == suite, EvalRun.evidence_dir == str(evidence_dir)))
    if run is None:
        run = EvalRun(suite=suite, evidence_dir=str(evidence_dir))
        db.add(run)
    for key, value in fields.items():
        setattr(run, key, value)
    db.flush()
    return run


def upsert_item(db: Session, run: EvalRun, *, case_id: str, variant: str = "", round_number: int = 1,
                derived: list[tuple[str, bool | None, dict, str]] | None = None, **fields) -> EvalRunItem:
    item = db.scalar(select(EvalRunItem).where(EvalRunItem.run_id == run.id, EvalRunItem.case_id == case_id,
                                               EvalRunItem.variant == variant, EvalRunItem.round_number == round_number))
    if item is None:
        item = EvalRunItem(run_id=run.id, case_id=case_id, variant=variant, round_number=round_number)
        db.add(item)
    for key, value in fields.items():
        setattr(item, key, value)
    db.flush()
    known = {kind for kind, _, _, _ in (derived or [])}
    for existing in list(item.checks):
        if existing.kind not in known:
            item.checks.remove(existing)  # delete-orphan 会把它删掉，集合本身也立刻反映现状
    for kind, met, evidence, note in derived or []:
        row = next((c for c in item.checks if c.kind == kind), None)
        if row is None:
            row = EvalCheck(kind=kind)
            item.checks.append(row)
        row.met, row.evidence, row.note, row.subject = met, evidence or {}, note, checks.subject(kind)
    db.flush()
    return item


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
