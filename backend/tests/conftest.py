"""测试夹具：独立测试库 datapilot_test + 临时 STORAGE_DIR（D-012、D-016 决策见 DECISIONS.md）。

测试库经本地 trust 认证以 postgres 管理员建删（便携版 pg 以 -A trust 初始化）。
每个测试函数独立事务回滚，保证隔离。
"""
import os
import shutil as _shutil
import tempfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

# R 执行测试需要 Rscript 在 PATH（pytest 启动环境可能未包含 R bin）
if _shutil.which("Rscript") is None:
    for _candidate in (
        r"C:\Program Files\R\R-4.5.2\bin\x64",
        r"C:\Program Files\R\R-4.4.2\bin\x64",
        r"C:\Program Files\R\R-4.3.3\bin\x64",
    ):
        if Path(_candidate).exists():
            os.environ["PATH"] = _candidate + os.pathsep + os.environ["PATH"]
            break

# 必须在导入 app 之前设置环境（config 在导入时读取 .env，环境变量优先级更高）
TEST_DB = "datapilot_test"
_TMP = Path(tempfile.mkdtemp(prefix="datapilot-test-"))
os.environ["DATABASE_URL"] = f"postgresql+psycopg://datapilot:datapilot@localhost:5432/{TEST_DB}"
os.environ["STORAGE_DIR"] = str(_TMP)
os.environ["LLM_MODE"] = "stub"
os.environ["LLM_MODEL"] = "deepseek-flash"
os.environ["LLM_BASE_URL"] = "https://api.deepseek.com"
os.environ["LLM_API_KEY"] = "fake"
os.environ["TEACHING_MODE"] = "false"  # 历史回归兼容；教学用例显式开启边界

_ADMIN = create_engine("postgresql+psycopg://postgres@localhost:5432/postgres")


@pytest.fixture(scope="session", autouse=True)
def _test_database():
    with _ADMIN.connect() as c:
        c.execution_options(isolation_level="AUTOCOMMIT")
        c.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DB}"'))
        c.execute(text(f'CREATE DATABASE "{TEST_DB}" OWNER datapilot ENCODING \'UTF8\''))
    from app.db.base import Base
    from app.db.seed import ensure_database_ready

    ensure_database_ready()  # 建表 + 演示数据
    yield
    # 先释放 app engine 的全部连接，否则 DROP 被 ObjectInUse 阻塞
    from app.db import base as app_base

    app_base.engine.dispose()
    _ADMIN.dispose()
    with create_engine("postgresql+psycopg://postgres@localhost:5432/postgres").connect() as c:
        c.execution_options(isolation_level="AUTOCOMMIT")
        c.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = :d AND pid <> pg_backend_pid()"
            ),
            {"d": TEST_DB},
        )
        c.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DB}"'))
    import shutil

    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture()
def db():
    """函数级会话；用例结束回滚，保证互不污染（seed 数据保留在库中）。"""
    from app.db.base import SessionLocal

    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture()
def client():
    """同步 httpx 测试客户端。每个用例独立运行线程（FastAPI 同步端点）。"""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def user_tokens(client):
    """注册两个用户并返回 token：alice（资源属主）、bob（跨用户访问者，AC-34）。"""
    out = {}
    for name in ("alice@example.com", "bob@example.com"):
        r = client.post(
            "/api/auth/register", json={"email": name, "password": "password123"}
        )
        if r.status_code == 400:  # 邮箱已注册（重跑）→ 登录
            r = client.post("/api/auth/login", json={"email": name, "password": "password123"})
        out[name] = r.json()["token"]
    return out


def auth_header(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
