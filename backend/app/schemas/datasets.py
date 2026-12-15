"""数据集模型（§9.1 datasets 端点契约）。"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ColumnProfile(BaseModel):
    name: str
    type: str
    missing_count: int
    missing_rate: float
    unique_count: int
    is_constant: bool
    duplicated_in_key: bool
    p5: float | None = None
    p50: float | None = None
    p95: float | None = None
    mean: float | None = None
    min: float | None = None
    max: float | None = None
    outlier_count: int | None = None


class DatasetProfile(BaseModel):
    row_count: int
    column_count: int
    columns: list[ColumnProfile]
    full_row_duplicates: int
    duplicate_example_row_ids: list[int]
    warnings: list[str]
    dataset_summary: str


class DatasetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    status: str
    format: str | None
    row_count: int | None
    profile: DatasetProfile | None = None  # 列表接口不含；详情接口含


class DatasetDetail(DatasetOut):
    original_filename: str
    columns: dict | None = None  # {names: [...], types: {col: type}}
    created_at: datetime


class UploadResult(BaseModel):
    datasets: list[DatasetOut]  # XLSX 多 sheet → 多条；上传即返回 processing 中
    skipped_sheets: list[str] = Field(default_factory=list)


class PreviewPage(BaseModel):
    columns: list[str]
    rows: list[dict]
    total: int
    page: int
    page_size: int
