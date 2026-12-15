"""评测中台六张表（docs/DECISIONS.md 与 docs/单多Agent对照维护.md 的纪律落库）。

与产品表分开：本模块自带 EvalBase，只有 `python -m scripts.evalhub db init` 会建表，
`ensure_database_ready()` 不碰它们，产品迁移与评测历史互不影响。

口径写死在列上：
- `eval_checks.met` 可为 NULL，NULL 是 **na（无法判定）**，不是 fail，也不许从分母里抹掉。
- `subject` 分 `product`（可当门禁）与 `harness`（只证跑批可信），两层永不合并成一个平均分。
- `spend_usd_*` 是产品跑批花费，`eval_spend_usd_*` 是评测自身花费（裁判/回放），两栏分记。
- `evidence`/`usage` 只放公开内容：后端回答、材料 id 与种类、用量事件；不存 private_data、不存登录 token。
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from evalhub import checks


def _new_uuid() -> str:
    return str(uuid.uuid4())


class EvalBase(DeclarativeBase):
    pass


class EvalRun(EvalBase):
    __tablename__ = "eval_runs"
    __table_args__ = (
        UniqueConstraint("suite", "evidence_dir", name="uq_eval_run_suite_evidence"),
        CheckConstraint(
            "status in ('planned','running','completed','cancelled','failed','imported','dry_run')",
            name="ck_eval_run_status",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    suite: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="completed", server_default="completed")
    model: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    variants: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    rounds: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    planned_turns: Mapped[int | None] = mapped_column(Integer)
    git_commit: Mapped[str | None] = mapped_column(Text)
    git_dirty: Mapped[bool | None] = mapped_column(Boolean)
    contract_fp: Mapped[str | None] = mapped_column(Text)
    cases_sha256: Mapped[str | None] = mapped_column(Text)
    corpus_sha256: Mapped[str | None] = mapped_column(Text)
    protocol_version: Mapped[str | None] = mapped_column(Text)
    budget_usd: Mapped[float | None] = mapped_column(Float)
    spend_usd_offpeak: Mapped[float | None] = mapped_column(Float)
    spend_usd_peak: Mapped[float | None] = mapped_column(Float)
    eval_spend_usd_offpeak: Mapped[float | None] = mapped_column(Float)
    eval_spend_usd_peak: Mapped[float | None] = mapped_column(Float)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evidence_dir: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    source_sha256: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    notes: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    items: Mapped[list["EvalRunItem"]] = relationship(back_populates="run", passive_deletes=True, cascade="all, delete-orphan")


class EvalRunItem(EvalBase):
    __tablename__ = "eval_run_items"
    __table_args__ = (
        UniqueConstraint("run_id", "case_id", "variant", "round_number", name="uq_eval_run_item_cell"),
        CheckConstraint("failure_class is null or failure_class in ('agent_error','infra_error')", name="ck_eval_item_failure_class"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    run_id: Mapped[str] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"), nullable=False)
    case_id: Mapped[str] = mapped_column(Text, nullable=False)
    variant: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    round_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    turn_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(Text)
    error_type: Mapped[str | None] = mapped_column(Text)
    failure_class: Mapped[str | None] = mapped_column(Text)
    elapsed_seconds: Mapped[float | None] = mapped_column(Float)
    provider_calls: Mapped[int | None] = mapped_column(Integer)
    provider_errors: Mapped[int | None] = mapped_column(Integer)
    format_retry_calls: Mapped[int | None] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_hit_tokens: Mapped[int | None] = mapped_column(BigInteger)
    cache_miss_tokens: Mapped[int | None] = mapped_column(BigInteger)
    reasoning_tokens: Mapped[int | None] = mapped_column(BigInteger)
    usage_complete: Mapped[bool | None] = mapped_column(Boolean)
    contract_fp: Mapped[str | None] = mapped_column(Text)
    spine_len: Mapped[int | None] = mapped_column(Integer)
    cards_graded: Mapped[int | None] = mapped_column(Integer)
    reply_chars: Mapped[int | None] = mapped_column(Integer)
    input_text: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    isolation: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    usage: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    run: Mapped[EvalRun] = relationship(back_populates="items")
    checks: Mapped[list["EvalCheck"]] = relationship(back_populates="item", passive_deletes=True, cascade="all, delete-orphan")


class EvalCheck(EvalBase):
    __tablename__ = "eval_checks"
    __table_args__ = (
        UniqueConstraint("item_id", "kind", name="uq_eval_check_item_kind"),
        CheckConstraint("subject in ('product','harness')", name="ck_eval_check_subject"),
        CheckConstraint("kind in (" + ",".join(f"'{kind}'" for kind in checks.KNOWN_KINDS) + ")", name="ck_eval_check_kind"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    item_id: Mapped[str] = mapped_column(ForeignKey("eval_run_items.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    met: Mapped[bool | None] = mapped_column(Boolean)
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    item: Mapped[EvalRunItem] = relationship(back_populates="checks")


class EvalScore(EvalBase):
    """裁判分数。永不进门禁；同一份公开内容 + 同一 rubric/裁判版本只算一次。"""

    __tablename__ = "eval_scores"
    __table_args__ = (
        UniqueConstraint("content_hash", "rubric_version", "judge_version", "item_key", name="uq_eval_score_cache"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"))
    item_id: Mapped[str | None] = mapped_column(ForeignKey("eval_run_items.id", ondelete="CASCADE"))
    case_id: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    variant: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    rubric_version: Mapped[str] = mapped_column(Text, nullable=False)
    judge_version: Mapped[str] = mapped_column(Text, nullable=False)
    judge_model: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    item_key: Mapped[str] = mapped_column(Text, nullable=False)
    met: Mapped[bool | None] = mapped_column(Boolean)
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    cost_usd_offpeak: Mapped[float | None] = mapped_column(Float)
    cost_usd_peak: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class EvalLabel(EvalBase):
    """人工标注。`consistency_round` 区分首标与一周后重标，用来当裁判一致性的分母。"""

    __tablename__ = "eval_labels"
    __table_args__ = (
        UniqueConstraint("case_id", "variant", "item_key", "labeler", "consistency_round", name="uq_eval_label_cell"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    item_id: Mapped[str | None] = mapped_column(ForeignKey("eval_run_items.id", ondelete="SET NULL"))
    case_id: Mapped[str] = mapped_column(Text, nullable=False)
    variant: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    item_key: Mapped[str] = mapped_column(Text, nullable=False)
    met: Mapped[bool | None] = mapped_column(Boolean)
    labeler: Mapped[str] = mapped_column(Text, nullable=False)
    consistency_round: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class EvalAlert(EvalBase):
    """线上回归告警。泄露/硬失败用规格限（首现即告警），比率类用控制限。"""

    __tablename__ = "eval_alerts"
    __table_args__ = (
        CheckConstraint("kind in ('spec_limit','control_limit')", name="ck_eval_alert_kind"),
        CheckConstraint("status in ('open','ack','closed')", name="ck_eval_alert_status"),
        UniqueConstraint("metric", "window", "status", name="uq_eval_alert_open_metric"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("eval_runs.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    metric: Mapped[str] = mapped_column(Text, nullable=False)
    window: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="open", server_default="open")
    observed: Mapped[float | None] = mapped_column(Float)
    baseline: Mapped[float | None] = mapped_column(Float)
    details: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
