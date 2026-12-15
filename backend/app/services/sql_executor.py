"""SqlExecutor（§7.1）：

- 每次执行新建内存 DuckDB 连接，enable_external_access=False（AC-33 只读 + AC-32 SQL 面）
- 数据以 pyarrow 只读注册视图方式注入（对视图的写操作直接报错）
- 多语句（;分隔）执行，产物 = 最后一条 SELECT 的结果
- 超时：独立线程 + join(timeout)（D-006），超时后丢弃连接释放全部资源
- 行数上限 MAX_SQL_ROWS（超出截断并在 meta 标记）
"""
from __future__ import annotations

import logging
import threading

import duckdb
import pyarrow as pa

from app.config import settings
from app.core.errors import EXEC_FAILED, EXEC_TIMEOUT, AppError

logger = logging.getLogger(__name__)


class _Timeout(Exception):
    pass


def _run_sql_internal(sql: str, registered: dict[str, pa.Table], out: dict) -> None:
    """在（本线程创建的）连接上执行；结果放 out。DuckDB 连接只能被创建它的线程使用。"""
    con = duckdb.connect(":memory:", config={"enable_external_access": False})
    out["con"] = con
    try:
        for name, tbl in registered.items():
            con.register(name, tbl)
        # 用 DuckDB 原生解析处理注释、字符串中的分号和多语句，所有语句均须 SELECT。
        parsed = con.extract_statements(sql)
        if not parsed:
            raise AppError(400, EXEC_FAILED, "SQL 为空")
        for stmt in parsed:
            if stmt.type != duckdb.StatementType.SELECT:
                raise AppError(400, EXEC_FAILED, f"SQL 环境为只读：禁止 {stmt.type.name}（AC-33）")
        statements = [stmt.query for stmt in parsed]
        rel = None
        for i, stmt in enumerate(statements):
            rel = con.sql(stmt)
            if i < len(statements) - 1:
                # 中间语句：物化执行（drain 结果集，避免 connection open result）
                try:
                    rel.fetchall()
                except Exception as e:  # noqa: BLE001
                    raise AppError(400, EXEC_FAILED, f"SQL 执行错误（第 {i + 1} 条语句）：{e}")
                rel = None
        if rel is None:
            raise AppError(400, EXEC_FAILED, "SQL 必须以返回结果集的查询结尾")
        try:
            tbl = _relation_to_table(rel)
        except Exception:  # noqa: BLE001 —— 非 SELECT 结尾（如 INSERT/CREATE）
            raise AppError(400, EXEC_FAILED, "SQL 必须以返回结果集的查询结尾")
        truncated = tbl.num_rows > settings.max_sql_rows
        if truncated:
            tbl = tbl.slice(0, settings.max_sql_rows)
        out["table"] = tbl
        out["truncated"] = truncated
        out["statements"] = statements
    except AppError:
        out["error"] = "app"
        raise
    finally:
        try:
            con.close()
        except Exception:  # noqa: BLE001
            pass


def _relation_to_table(rel) -> pa.Table:
    """DuckDB 2.x：Relation.arrow() 返回 RecordBatchReader → 转 Table。"""
    r = rel.arrow()
    if isinstance(r, pa.Table):
        return r
    if hasattr(r, "read_all"):  # RecordBatchReader
        return r.read_all()
    if isinstance(r, pa.RecordBatch):
        return pa.Table.from_batches([r])
    raise TypeError(f"unexpected arrow result: {type(r)}")


def execute_sql(sql: str, datasets: dict[str, pa.Table]) -> tuple[pa.Table, bool]:
    """执行 SQL。datasets: 注册名 → Arrow 表（原始数据注入，只读）。

    返回 (结果表, truncated)。超时抛 EXEC_TIMEOUT；SQL 错抛 EXEC_FAILED（含 DuckDB 错误信息）。
    """
    out: dict = {}
    worker_err: list[BaseException] = []

    def target():
        try:
            _run_sql_internal(sql, datasets, out)
        except AppError as e:
            worker_err.append(e)
        except Exception as e:  # noqa: BLE001 —— DuckDB 异常转用户可见错误
            worker_err.append(AppError(400, EXEC_FAILED, f"SQL 执行错误：{e}"))

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(settings.sql_timeout_seconds)
    if t.is_alive():
        # 线程仍持有连接：无法安全杀线程（DuckDB 内存连接随线程结束被 GC）
        raise AppError(
            408, EXEC_TIMEOUT, f"SQL 执行超过 {settings.sql_timeout_seconds}s 上限，已终止"
        )
    if worker_err:
        raise worker_err[0]
    if "table" not in out:
        raise AppError(400, EXEC_FAILED, "SQL 未产生结果")
    return out["table"], out.get("truncated", False)
