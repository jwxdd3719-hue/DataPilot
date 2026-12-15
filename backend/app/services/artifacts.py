"""ArtifactManager（§6.1 / §5.2）：

- 产物落盘（parquet/result.json/chart）至 artifacts/<id>/
- content_hash：逻辑哈希 = SHA-256( 规范化(列名+类型序列, 行数, 每行规范化值) )
  与时间戳等物理因素无关 → 同一逻辑数据重复执行哈希不变（支撑 R3）
- 依赖边（artifact_edges）：upstream → downstream
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import storage
from app.db import models


def parquet_logical_hash(table: pa.Table) -> str:
    """逻辑哈希：schema(列名+类型序列, 按列名排序) + 行数 + 逐行规范化值(排序后)。

    与物理因素（parquet 批次大小、行序、时间戳）无关——DuckDB GROUP BY 输出顺序
    不稳定，故行值序列排序后哈希，保证同一逻辑数据重复执行哈希不变（R3 前提）。
    """
    h = hashlib.sha256()
    col_names = sorted(table.column_names)
    schema_repr = [
        (name, str(table.schema.field(name).type)) for name in col_names
    ]
    h.update(json.dumps(schema_repr, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    rows = table.select(col_names).to_pylist()
    h.update(str(len(rows)).encode())
    canon_rows = sorted(
        (json.dumps([_canon(r.get(c)) for c in col_names], ensure_ascii=False, default=str) for r in rows)
    )
    for line in canon_rows:
        h.update(line.encode("utf-8"))
    return h.hexdigest()


def _canon(v):
    if v is None:
        return None
    if isinstance(v, float) and v == int(v) and abs(v) < 1e15:
        return int(v)  # 10.0 与 10 视为同值（CSV→parquet 类型漂移容错）
    if isinstance(v, (bytes, bytearray)):
        return v.hex()
    if isinstance(v, (datetime,)):
        return v.isoformat()
    import datetime as _dt

    if isinstance(v, (_dt.date,)):
        return v.isoformat()
    return v


class ArtifactManager:
    def __init__(self, db: Session):
        self.db = db

    # ---------- 创建 ----------
    def create_sql_product(
        self,
        project_id: str,
        execution_id: str,
        table: pa.Table,
        inputs: list[str],
        truncated: bool,
    ) -> models.Artifact:
        """SQL 数据产物：parquet + 元数据 + 哈希。"""
        artifact = models.Artifact(
            project_id=project_id,
            kind="sql_product",
            uri="pending",
            status="valid",
            produced_by_execution_id=execution_id,
            produced_at=datetime.now(timezone.utc),
        )
        self.db.add(artifact)
        self.db.flush()
        d = storage.artifact_dir(artifact.id)
        path = d / "data.parquet"
        pq.write_table(table, path)
        artifact.uri = storage.relpath(path)
        artifact.content_hash = parquet_logical_hash(table)
        artifact.meta = {
            "schema": [(f.name, str(f.type)) for f in table.schema],
            "row_count": table.num_rows,
            "inputs": inputs,  # 生成该产物所用的 dataset 名（§7.1）
            "truncated": truncated,
        }
        self.db.flush()
        return artifact

    def create_r_result(self, project_id: str, execution_id: str, result: dict, charts: list[str]) -> models.Artifact:
        """R 分析结果：result.json + charts 清单 + 哈希（对 result 规范化 JSON）。"""
        artifact = models.Artifact(
            project_id=project_id,
            kind="r_result",
            uri="pending",
            status="valid",
            produced_by_execution_id=execution_id,
            produced_at=datetime.now(timezone.utc),
        )
        self.db.add(artifact)
        self.db.flush()
        d = storage.artifact_dir(artifact.id)
        path = d / "result.json"
        canon = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        path.write_text(canon, encoding="utf-8")
        artifact.uri = storage.relpath(path)
        artifact.content_hash = hashlib.sha256(canon.encode("utf-8")).hexdigest()
        artifact.meta = {"charts": charts, "method": result.get("method")}
        self.db.flush()
        return artifact

    def create_report(self, project_id: str, markdown: str, deps: list[str]) -> models.Artifact:
        """分析报告（M4 起由 ReportGenerator 调用）。deps = 依赖的 artifact id 列表。"""
        artifact = models.Artifact(
            project_id=project_id,
            kind="report",
            uri="pending",
            status="valid",
        )
        self.db.add(artifact)
        self.db.flush()
        d = storage.artifact_dir(artifact.id)
        path = d / "report.md"
        path.write_text(markdown, encoding="utf-8")
        artifact.uri = storage.relpath(path)
        artifact.content_hash = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
        artifact.produced_at = datetime.now(timezone.utc)
        artifact.meta = {"deps": deps}
        self.db.flush()
        for dep in deps:
            self.db.add(models.ArtifactEdge(downstream_id=artifact.id, upstream_id=dep))
        self.db.flush()
        return artifact

    # ---------- 查询 ----------
    def current_valid(self, project_id: str, kind: str) -> models.Artifact | None:
        """当前结果指针：该 kind 最新的 valid 产物（§5.1）。"""
        return self.db.scalar(
            select(models.Artifact)
            .where(
                models.Artifact.project_id == project_id,
                models.Artifact.kind == kind,
                models.Artifact.status == "valid",
            )
            .order_by(models.Artifact.produced_at.desc())
            .limit(1)
        )

    def downstream_ids(self, artifact_id: str) -> set[str]:
        """直接下游（不含自身）。"""
        rows = self.db.scalars(
            select(models.ArtifactEdge.downstream_id).where(models.ArtifactEdge.upstream_id == artifact_id)
        ).all()
        return set(rows)

    def add_edge(self, upstream_id: str, downstream_id: str) -> None:
        """幂等加边（PG 主键去重）。"""
        exists = self.db.get(models.ArtifactEdge, (downstream_id, upstream_id))
        if exists is None:
            self.db.add(models.ArtifactEdge(downstream_id=downstream_id, upstream_id=upstream_id))
            self.db.flush()
