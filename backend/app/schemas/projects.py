"""项目模型（§9.1 GET /projects/{pid} 详情契约：datasets 概要 + 当前 run + 产物指针）。"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=2000)


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str
    status: str
    created_at: datetime
    updated_at: datetime


class DatasetBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    status: str
    format: str | None
    row_count: int | None


class ArtifactPointer(BaseModel):
    """当前产物指针：按 kind 取最新 valid（§5.1「当前结果指针」）。"""

    kind: str
    id: str
    status: str
    produced_at: datetime | None


class RunBrief(BaseModel):
    id: str
    status: str
    waiting_on: dict | None
    updated_at: datetime | None


class ProjectDetail(ProjectOut):
    datasets: list[DatasetBrief]
    current_run: RunBrief | None
    artifacts: list[ArtifactPointer]


class ProjectListOut(BaseModel):
    items: list[ProjectOut]
    total: int
    page: int
    page_size: int
