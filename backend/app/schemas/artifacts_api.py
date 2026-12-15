"""代码/执行/产物 API 模型（§9.1）。"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class CodeSaveIn(BaseModel):
    content: str = Field(min_length=1, max_length=200_000)


class CodeVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    language: str
    version: int
    content: str | None = None  # 列表用不含 content，详情含
    source: str
    parent_version_id: str | None
    created_at: datetime


class ExecutionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    trigger: str
    status: str
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None
    error: dict | None
    artifact_ids: list[str] = Field(default_factory=list)


class CurrentCodeOut(BaseModel):
    language: str
    version: int | None
    content: str | None
    versions: list[CodeVersionOut]
    latest_execution: ExecutionOut | None


class ExecuteResult(BaseModel):
    execution_id: str
    status: str


class ArtifactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    uri: str
    status: str
    content_hash: str | None
    meta: dict
    produced_by_execution_id: str | None
    produced_at: datetime | None
    created_at: datetime


class ArtifactListOut(BaseModel):
    items: list[ArtifactOut]
