"""FastAPI 入口。运行（backend 目录下）：

    .venv/Scripts/python -m uvicorn app.main:app --port 8000
"""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api import auth, projects, learning, conversation, settings as settings_api
from app.config import settings
from app.core.errors import register_error_handlers
from app.db.base import get_db
from app.db.seed import ensure_database_ready


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_database_ready()  # 幂等：建表 + 演示数据
    if settings.llm_mode == "real":
        from app.agents.model_profile import normalize_endpoint

        settings.llm_model, settings.llm_reasoning_effort = normalize_endpoint(
            settings.llm_base_url, settings.llm_model, settings.llm_reasoning_effort
        )  # 白名单外或档位与模型不匹配时直接拒绝启动，避免半程失败
    if settings.teaching_mode:
        from sqlalchemy import update
        from app.db.base import SessionLocal
        from app.db.models import LearningTurn
        from app.services.profile_backfill import backfill
        with SessionLocal() as db:
            backfill(db)
            db.execute(update(LearningTurn).where(LearningTurn.status == "processing").values(status="error",error="服务重启中断了回复，请重试；问题和图片已保留。"))
            db.commit()
    yield


app = FastAPI(title="DataPilot API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
register_error_handlers(app)
app.include_router(auth.router)
app.include_router(projects.router)
app.include_router(learning.router)
app.include_router(conversation.router)
app.include_router(settings_api.router)
if not settings.teaching_mode:
    from app.api import code, datasets, messages, plans
    app.include_router(datasets.router)
    app.include_router(code.router)
    app.include_router(messages.router)
    app.include_router(plans.router)

@app.middleware("http")
async def teaching_boundary(request, call_next):
    # 动态开关也拦截兼容模式已挂载的旧 API，防止仅隐藏前端。
    path=request.url.path
    if settings.teaching_mode and request.method not in ("GET","HEAD","OPTIONS") and (path.startswith("/api/projects") or path.startswith("/api/learning/projects/")):
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=410,content={"error":{"code":"SINGLE_CONVERSATION","message":"请在主对话中继续学习，历史主题仅供查阅"}})
    legacy_parts=("/datasets", "/code-versions", "/executions", "/artifacts", "/plans", "/runs", "/reports", "/messages", "/code/")
    if settings.teaching_mode and path.startswith("/api/") and not path.startswith("/api/learning/") and any(part in path for part in legacy_parts):
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=410,content={"error":{"code":"TEACHING_ONLY","message":"当前为学习助手模式，不提供数据文件上传或代码执行"}})
    return await call_next(request)


@app.get("/api/health")
def health(db: Session = Depends(get_db)) -> dict:
    db.execute(text("SELECT 1"))
    return {"status": "ok", "db": "ok", "llm_mode": settings.llm_mode, "teaching_mode": settings.teaching_mode}
