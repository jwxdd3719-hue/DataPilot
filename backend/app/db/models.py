"""ORM 模型（开发文档 §5.1 强约束映射；主键一律 UUID 字符串，均含 created_at）。

删除语义：project 级联删除由数据库 ondelete=CASCADE 完成（§9.1 DELETE /projects/{pid}），
关系一律 passive_deletes，不依赖 ORM 逐行删。
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    LargeBinary,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _new_uuid() -> str:
    return str(uuid.uuid4())


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    email: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = _created_at()

    projects: Mapped[list["Project"]] = relationship(back_populates="user", passive_deletes=True)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    status: Mapped[str] = mapped_column(Text, default="active", server_default="active")
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )  # D-014：§10.1 项目列表需展示更新时间

    user: Mapped[User] = relationship(back_populates="projects")
    datasets: Mapped[list["Dataset"]] = relationship(back_populates="project", passive_deletes=True)
    plans: Mapped[list["AnalysisPlan"]] = relationship(back_populates="project", passive_deletes=True)
    code_versions: Mapped[list["CodeVersion"]] = relationship(back_populates="project", passive_deletes=True)
    executions: Mapped[list["Execution"]] = relationship(back_populates="project", passive_deletes=True)
    artifacts: Mapped[list["Artifact"]] = relationship(back_populates="project", passive_deletes=True)
    messages: Mapped[list["Message"]] = relationship(back_populates="project", passive_deletes=True)
    runs: Mapped[list["AnalysisRun"]] = relationship(back_populates="project", passive_deletes=True)


class Dataset(Base):
    __tablename__ = "datasets"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    original_filename: Mapped[str] = mapped_column(Text, nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)  # 原文件相对 storage/ 路径
    parquet_path: Mapped[str | None] = mapped_column(Text)
    format: Mapped[str | None] = mapped_column(Text)  # csv|xlsx
    row_count: Mapped[int | None] = mapped_column(BigInteger)
    columns: Mapped[dict | None] = mapped_column(JSONB)
    profile: Mapped[dict | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, default="processing", server_default="processing")
    created_at: Mapped[datetime] = _created_at()

    project: Mapped[Project] = relationship(back_populates="datasets")


class AnalysisPlan(Base):
    __tablename__ = "analysis_plans"
    __table_args__ = (UniqueConstraint("project_id", "version", name="uq_plan_project_version"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    version: Mapped[int] = mapped_column(nullable=False)
    content: Mapped[dict] = mapped_column(JSONB, nullable=False)  # 附录 A 结构
    status: Mapped[str] = mapped_column(
        Text, nullable=False
    )  # draft|awaiting_approval|approved|cancelled|superseded
    source: Mapped[str] = mapped_column(Text, default="agent", server_default="agent")  # agent|user_modified
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()

    project: Mapped[Project] = relationship(back_populates="plans")


class CodeVersion(Base):
    __tablename__ = "code_versions"
    __table_args__ = (
        CheckConstraint("language IN ('sql', 'r')", name="ck_code_language"),
        UniqueConstraint("project_id", "language", "version", name="uq_code_project_lang_version"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    plan_id: Mapped[str | None] = mapped_column(ForeignKey("analysis_plans.id", ondelete="SET NULL"))
    language: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(nullable=False)  # 项目内按语言全局递增（D-007）
    content: Mapped[str] = mapped_column(Text, nullable=False)
    parent_version_id: Mapped[str | None] = mapped_column(ForeignKey("code_versions.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(Text, nullable=False, default="agent", server_default="agent")
    created_at: Mapped[datetime] = _created_at()

    project: Mapped[Project] = relationship(back_populates="code_versions")


class Execution(Base):
    __tablename__ = "executions"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)  # 权限主体（PRD 11.1）
    code_version_id: Mapped[str] = mapped_column(ForeignKey("code_versions.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)  # sql|r
    trigger: Mapped[str] = mapped_column(Text, nullable=False)  # agent|user
    status: Mapped[str] = mapped_column(Text, nullable=False, default="running", server_default="running")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column()
    error: Mapped[dict | None] = mapped_column(JSONB)  # {stage,message,line,stderr_tail}
    workdir: Mapped[str | None] = mapped_column(Text)  # storage/exec/<id>/
    created_at: Mapped[datetime] = _created_at()

    project: Mapped[Project] = relationship(back_populates="executions")


class Artifact(Base):
    __tablename__ = "artifacts"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)  # sql_product|r_result|report
    uri: Mapped[str] = mapped_column(Text, nullable=False)  # 相对 storage/ 的路径
    meta: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    content_hash: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="valid", server_default="valid")
    produced_by_execution_id: Mapped[str | None] = mapped_column(
        ForeignKey("executions.id", ondelete="SET NULL")
    )
    produced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()

    project: Mapped[Project] = relationship(back_populates="artifacts")


class ArtifactEdge(Base):
    """依赖边：upstream → downstream（§5.1）。"""

    __tablename__ = "artifact_edges"

    downstream_id: Mapped[str] = mapped_column(
        ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True
    )
    upstream_id: Mapped[str] = mapped_column(ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)  # user|assistant|system
    content: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = _created_at()

    project: Mapped[Project] = relationship(back_populates="messages")


class AnalysisRun(Base):
    __tablename__ = "analysis_runs"

    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    thread_id: Mapped[str] = mapped_column(Text, nullable=False)  # LangGraph thread（= run_id）
    # D-001：含 superseded 的完整状态集
    # routing|awaiting_approval|executing|evaluating|report_ready|error|cancelled|superseded
    status: Mapped[str] = mapped_column(Text, nullable=False, default="routing", server_default="routing")
    waiting_on: Mapped[dict | None] = mapped_column(JSONB)  # 如 {"type":"plan_approval","plan_id":...}
    input_message_id: Mapped[str | None] = mapped_column(ForeignKey("messages.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    created_at: Mapped[datetime] = _created_at()

    project: Mapped[Project] = relationship(back_populates="runs")


class LearningTurn(Base):
    """独立教学轮次，用户内容和生成状态一起持久化。"""
    __tablename__ = "learning_turns"
    __table_args__ = (UniqueConstraint("project_id", "client_id", name="uq_learning_client"),)
    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    client_id: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, default="")
    action: Mapped[str] = mapped_column(Text, default="message")
    material_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="processing")
    reply: Mapped[str] = mapped_column(Text, default="")
    mode: Mapped[str] = mapped_column(Text, default="code_tutor")
    topic: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class ProfileMigration(Base):
    """一次性补录的提交标记，防止重启后重新导入学生主动清除的记录。"""
    __tablename__ = "profile_migrations"
    version: Mapped[str] = mapped_column(Text, primary_key=True)
    created_at: Mapped[datetime] = _created_at()


class LearningEvidence(Base):
    """仅存受控标签。删除来源轮次时，连同该轮的画像依据一起移除。"""
    __tablename__ = "learning_evidence"
    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    turn_id: Mapped[str | None] = mapped_column(ForeignKey("learning_turns.id", ondelete="CASCADE"), unique=True)
    exercise_id: Mapped[str | None] = mapped_column(ForeignKey("learning_materials.id", ondelete="CASCADE"), index=True)
    skill: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str | None] = mapped_column(Text)
    cause: Mapped[str | None] = mapped_column(Text)
    preferences: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = _created_at()


class LearningImage(Base):
    __tablename__ = "learning_images"
    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    turn_id: Mapped[str | None] = mapped_column(ForeignKey("learning_turns.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    mime: Mapped[str] = mapped_column(Text)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = _created_at()


class LearningMaterial(Base):
    __tablename__ = "learning_materials"
    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    turn_id: Mapped[str] = mapped_column(ForeignKey("learning_turns.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    content: Mapped[dict] = mapped_column(JSONB, default=dict)
    private_data: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = _created_at()


class LearningConversation(Base):
    """一个账号下的独立会话；project 仅为复用所有权的内部容器（V1.5 起一个账号可有多个）。"""
    __tablename__ = "learning_conversations"
    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(Text, default="", server_default="")
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # 内容已清除的墓碑
    state: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = _created_at()


class LearningAgentCall(Base):
    """保存可恢复的调用结果；公开接口只返回调用摘要，不返回私有练习答案。"""
    __tablename__ = "learning_agent_calls"
    __table_args__ = (UniqueConstraint("turn_id", "slot", name="uq_learning_agent_slot"),)
    id: Mapped[str] = mapped_column(Text, primary_key=True, default=_new_uuid)
    turn_id: Mapped[str] = mapped_column(ForeignKey("learning_turns.id", ondelete="CASCADE"), index=True)
    slot: Mapped[str] = mapped_column(Text)
    agent: Mapped[str] = mapped_column(Text)
    task: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="processing")
    attempts: Mapped[int] = mapped_column(default=0)
    duration_ms: Mapped[int] = mapped_column(default=0)
    # V1.5 用量观测：只存 token 计数与模型/档位标识，未上报的调用留 NULL 而不是当成 0。
    llm_calls: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_hit_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_miss_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer)
    model: Mapped[str | None] = mapped_column(Text)
    effort: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class KnowledgeChunk(Base):
    """后台发布的公共教学资料；学生对话、图片、私有练习答案不进入此表。"""
    __tablename__ = "knowledge_chunks"
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    source_id: Mapped[str] = mapped_column(Text, index=True)
    title: Mapped[str] = mapped_column(Text)
    section: Mapped[str] = mapped_column(Text)
    version: Mapped[str] = mapped_column(Text)
    domains: Mapped[list] = mapped_column(JSONB)
    kind: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    keywords: Mapped[list] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = _created_at()
