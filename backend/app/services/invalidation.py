"""InvalidationEngine（§6.2，失效规则 R1–R7）与执行编排。

规则速查：
R1 保存代码新版本        → 仅创建版本行，产物状态不变
R2 SQL 执行成功且哈希变  → 新 sql_product(valid)；旧产物传递闭包 → stale
R3 SQL 执行成功哈希不变  → 仅记执行，不建产物不失效
R4 保存 R 新版本         → 依赖当前 r_result 的下游（report）→ stale
R5 R 执行成功            → 新 r_result(valid)+挂边；旧 r_result 下游 → stale；自动触发验证与报告重生成
R6 计划实质变更获批准    → 旧计划产物传递闭包 → stale；终止执行中旧 run
R7 删除 dataset          → 该 dataset 派生的下游 → stale

包含 save_code_version / run_sql_execution / run_r_execution / mark_stale_closure
等幂等服务（图与 REST 共用，§4.3 D2）。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import pyarrow.parquet as pq
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import storage
from app.core.errors import EXEC_FAILED, NOT_FOUND, AppError
from app.db import models
from app.services.artifacts import ArtifactManager
from app.services.sql_executor import execute_sql

logger = logging.getLogger(__name__)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


# ---------- R1 / R4：保存代码版本 ----------
def save_code_version(
    db: Session,
    project_id: str,
    language: str,
    content: str,
    source: str = "user",  # agent|user|restore
    plan_id: str | None = None,
    parent_version_id: str | None = None,
) -> models.CodeVersion:
    """R1（SQL）/ R4（R）：创建新版本行；SQL 不失效任何产物，R 立即失效依赖当前 r_result 的下游。"""
    max_v = db.scalar(
        select(models.CodeVersion.version).where(
            models.CodeVersion.project_id == project_id,
            models.CodeVersion.language == language,
        ).order_by(models.CodeVersion.version.desc()).limit(1)
    ) or 0

    old_current = None
    if language == "r":
        # R4：保存 R 新版本 → 依赖当前 r_result 的下游（report）标记 stale
        old_r = ArtifactManager(db).current_valid(project_id, "r_result")
        if old_r is not None:
            old_current = old_r.id

    cv = models.CodeVersion(
        project_id=project_id, language=language, version=max_v + 1,
        content=content, source=source, plan_id=plan_id, parent_version_id=parent_version_id,
    )
    db.add(cv)
    db.flush()

    if old_current is not None:
        stale_ids = mark_stale_closure(db, old_current)
        logger.info("R4: project %s R code v%d saved, stale: %s", project_id, cv.version, stale_ids)

    db.commit()
    db.refresh(cv)
    return cv


# ---------- 传递闭包失效 ----------
def mark_stale_closure(db: Session, root_artifact_id: str) -> list[str]:
    """BFS 收集下游传递闭包 → 全部标记 stale（含起点自身）。返回受影响 id。"""
    visited: set[str] = set()
    queue = [root_artifact_id]
    while queue:
        aid = queue.pop()
        if aid in visited:
            continue
        visited.add(aid)
        downs = db.scalars(
            select(models.ArtifactEdge.downstream_id).where(models.ArtifactEdge.upstream_id == aid)
        ).all()
        queue.extend(downs)
    for aid in visited:
        a = db.get(models.Artifact, aid)
        if a is not None:
            a.status = "stale"
    db.flush()
    return sorted(visited)


# ---------- R2 / R3：SQL 执行 ----------
def run_sql_execution(
    db: Session,
    project_id: str,
    user_id: str,
    code_version: models.CodeVersion,
    trigger: str,
) -> models.Execution:
    """执行 SQL 版本：R2（哈希变→新产物+失效闭包）/ R3（哈希同→仅记录）。"""
    execution = models.Execution(
        project_id=project_id, user_id=user_id, code_version_id=code_version.id,
        kind="sql", trigger=trigger, status="running",
        started_at=now_utc(),
    )
    db.add(execution)
    db.flush()
    workdir = storage.exec_dir(execution.id)
    execution.workdir = storage.relpath(workdir)
    db.flush()

    # 输入：项目内全部 ready dataset（按 dataset 名注册；重名冲突报错）
    datasets: dict[str, object] = {}
    names: dict[str, str] = {}
    dss = db.scalars(
        select(models.Dataset).where(
            models.Dataset.project_id == project_id, models.Dataset.status == "ready"
        )
    ).all()
    for ds in dss:
        if ds.parquet_path is None:
            continue
        if ds.name in names:
            raise AppError(400, EXEC_FAILED, f"数据集重名冲突：{ds.name}（请重命名后重试）")
        names[ds.name] = ds.id
        datasets[ds.name] = pq.read_table(storage.abspath(ds.parquet_path))

    try:
        table, truncated = execute_sql(code_version.content, datasets)
    except AppError as e:
        execution.status = "timeout" if e.code == "EXEC_TIMEOUT" else "failed"
        execution.finished_at = now_utc()
        execution.duration_ms = int((execution.finished_at - execution.started_at).total_seconds() * 1000)
        execution.error = {"stage": "sql_exec", "message": e.message, "line": None, "stderr_tail": None}
        db.commit()
        raise
    except Exception as e:  # noqa: BLE001
        execution.status = "failed"
        execution.finished_at = now_utc()
        execution.error = {"stage": "sql_exec", "message": str(e), "line": None, "stderr_tail": None}
        db.commit()
        raise

    # 产物判定：R2 / R3
    from app.services.artifacts import parquet_logical_hash

    new_hash = parquet_logical_hash(table)
    am = ArtifactManager(db)
    current = am.current_valid(project_id, "sql_product")
    # 也可能与「最新 stale 产物」哈希相同（编辑后改回）——仅按语义对比当前 valid
    r2 = current is None or current.content_hash != new_hash

    if r2:
        artifact = am.create_sql_product(
            project_id, execution.id, table, inputs=sorted(names), truncated=truncated,
        )
        # R2：旧 valid sql_product 及其传递闭包 → stale（旧根 + 新产物共存期间按最新指针）
        if current is not None:
            stale_ids = mark_stale_closure(db, current.id)
            logger.info("R2: project %s new sql_product %s, stale: %s", project_id, artifact.id, stale_ids)
        execution.status = "succeeded"
        execution.finished_at = now_utc()
        execution.duration_ms = int((execution.finished_at - execution.started_at).total_seconds() * 1000)
        db.commit()
        db.refresh(execution)
        return execution
    else:
        # R3：哈希不变 → 不建产物不失效
        execution.status = "succeeded"
        execution.finished_at = now_utc()
        execution.duration_ms = int((execution.finished_at - execution.started_at).total_seconds() * 1000)
        logger.info("R3: project %s sql result unchanged (hash=%s…)", project_id, new_hash[:12])
        db.commit()
        db.refresh(execution)
        return execution


# ---------- R5：R 执行 ----------
def run_r_execution(
    db: Session,
    project_id: str,
    user_id: str,
    code_version: models.CodeVersion,
    trigger: str,
) -> models.Execution:
    """执行 R 版本（M3 实装 RExecutor；此处占位契约：成功→新 r_result+挂边+失效旧下游）。

    输入 = 当前 valid sql_product（若有）或全部 ready datasets（交接产物优先，§6 交接语义）。
    """
    execution = models.Execution(
        project_id=project_id, user_id=user_id, code_version_id=code_version.id,
        kind="r", trigger=trigger, status="running", started_at=now_utc(),
    )
    db.add(execution)
    db.flush()
    execution.workdir = storage.relpath(storage.exec_dir(execution.id))
    db.flush()

    from app.services.r_executor import execute_r

    am = ArtifactManager(db)
    sql_product = am.current_valid(project_id, "sql_product")

    # 输入清单：SQL 交接产物（或数据集）
    if sql_product is not None:
        input_path = storage.abspath(sql_product.uri)
        input_spec = {"logical_name": "data", "parquet": input_path}
        meta_inputs = [f"sql_product:{sql_product.id[:8]}"]
    else:
        dss = db.scalars(
            select(models.Dataset).where(
                models.Dataset.project_id == project_id, models.Dataset.status == "ready"
            )
        ).all()
        if not dss:
            _fail_execution(db, execution, "r_exec", "无可用的输入数据（先上传数据或执行 SQL）")
            raise AppError(400, EXEC_FAILED, "无可用的输入数据（先上传数据或执行 SQL）")
        # 输入逻辑名统一为 "data"（§7.2 约定的固定交接名，r_codegen 提示词同样约定）
        input_spec = {
            "logical_name": "data",
            "parquet": storage.abspath(dss[0].parquet_path),
        }
        meta_inputs = [d.name for d in dss]

    try:
        result, charts, err = execute_r(code_version.content, execution, input_spec)
    except AppError as e:
        _fail_execution(db, execution, "r_exec", e.message)
        raise

    if err is not None:
        is_timeout = "上限" in (err.get("message") or "") or err.get("stage") == "timeout"
        if is_timeout:
            execution.status = "timeout"
        _fail_execution(
            db, execution, err.get("stage", "r_exec"), err.get("message", "R 执行失败"),
            line=err.get("line"), stderr_tail=err.get("stderr_tail"),
        )
        if is_timeout:
            execution.status = "timeout"  # _fail_execution 会置 failed，覆盖回 timeout
            db.commit()
        raise AppError(400, EXEC_FAILED, err.get("message", "R 执行失败"))

    # R5：新 r_result + 挂边（sql_product → r_result）+ 旧 r_result 下游失效
    artifact = am.create_r_result(project_id, execution.id, result, charts)
    artifact.meta = {**artifact.meta, "inputs": meta_inputs}
    # 图表文件从 exec/outputs 拷贝进 artifact 目录（产物自包含，file?name= 可取）
    import shutil as _shutil

    if execution.workdir:
        exec_out = storage.abspath(execution.workdir) / "outputs"
        art_dir = storage.artifact_dir(artifact.id)
        for chart in charts:
            src = exec_out / chart
            if src.exists():
                _shutil.copyfile(src, art_dir / chart)
    db.flush()
    if sql_product is not None:
        am.add_edge(upstream_id=sql_product.id, downstream_id=artifact.id)
    old_r = [a for a in db.scalars(
        select(models.Artifact).where(
            models.Artifact.project_id == project_id,
            models.Artifact.kind == "r_result",
            models.Artifact.status == "valid",
        )
    ).all() if a.id != artifact.id]
    for old in old_r:
        stale_ids = mark_stale_closure(db, old.id)
        logger.info("R5: project %s stale chain: %s", project_id, stale_ids)

    execution.status = "succeeded"
    execution.finished_at = now_utc()
    execution.duration_ms = int((execution.finished_at - execution.started_at).total_seconds() * 1000)
    db.commit()
    db.refresh(execution)

    # R5 附带：自动触发验证与报告重生成（M4 实装 pipeline；M3 暂记 DECISIONS 占位）
    _post_execution_hook(db, project_id, execution)
    return execution


def _fail_execution(db: Session, execution: models.Execution, stage: str, message: str,
                    line: int | None = None, stderr_tail: str | None = None) -> None:
    execution.status = "failed"
    execution.finished_at = now_utc()
    execution.duration_ms = int((execution.finished_at - execution.started_at).total_seconds() * 1000)
    execution.error = {"stage": stage, "message": message, "line": line, "stderr_tail": stderr_tail}
    db.commit()


def _post_execution_hook(db: Session, project_id: str, execution: models.Execution) -> None:
    """R5 自动验证/报告重生成钩子——M4 由 post_execution_pipeline 实现（D-004）。"""
    try:
        from app.services import pipeline  # M4 提供

        pipeline.post_execution_pipeline(db, project_id, execution)
    except ImportError:
        logger.info("post_execution_pipeline 未实装（M4 里程碑）——跳过自动验证/报告")


# ---------- R6：计划变更失效 ----------
def invalidate_for_plan_change(db: Session, project_id: str) -> list[str]:
    """R6：计划实质变更获批后，旧计划产物传递闭包全部 stale，终止执行中的 run。"""
    am = ArtifactManager(db)
    stale_all: set[str] = set()
    for kind in ("sql_product", "r_result", "report"):
        cur = am.current_valid(project_id, kind)
        if cur is not None:
            stale_all.update(mark_stale_closure(db, cur.id))
    # 终止执行中 run（superseded，D-001）
    active_runs = db.scalars(
        select(models.AnalysisRun).where(
            models.AnalysisRun.project_id == project_id,
            models.AnalysisRun.status.in_(["routing", "awaiting_approval", "executing", "evaluating"]),
        )
    ).all()
    for run in active_runs:
        run.status = "superseded"
    db.flush()
    return sorted(stale_all)


# ---------- R7：dataset 删除失效 ----------
def invalidate_for_dataset_delete(db: Session, project_id: str, dataset_name: str) -> list[str]:
    """R7：删除 dataset → 依赖该 dataset 的 sql_product 起点闭包 → stale。

    依赖判定：sql_product.meta.inputs 含该 dataset 名。
    """
    products = db.scalars(
        select(models.Artifact).where(
            models.Artifact.project_id == project_id,
            models.Artifact.kind == "sql_product",
        )
    ).all()
    stale_all: set[str] = set()
    for p in products:
        inputs = (p.meta or {}).get("inputs", [])
        if dataset_name in inputs:
            stale_all.update(mark_stale_closure(db, p.id))
    db.flush()
    return sorted(stale_all)
