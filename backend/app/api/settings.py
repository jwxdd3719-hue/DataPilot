"""全局模型设置接口：只接受 model_profile 白名单内的组合，改动仅作用于当前进程。

不在这里做 provider 动态发现，也不接受任意模型ID：教学契约、费用估算与
上下文占用口径都绑定白名单里的档案，任意ID会让这些口径失去意义。
"""
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.services.model_settings import current_llm_settings, update_llm_settings
from app.core.errors import AppError
from app.core.security import get_current_user
from app.db import models as m

router = APIRouter(prefix="/api/settings", tags=["settings"])


class LlmIn(BaseModel):
    model: str | None = None
    reasoning_effort: Literal["off", "low", "medium", "high"] | None = None


@router.get("/llm")
def read_llm(_: m.User = Depends(get_current_user)) -> dict:
    return current_llm_settings()


@router.patch("/llm")
def patch_llm(body: LlmIn, _: m.User = Depends(get_current_user)) -> dict:
    if body.model is None and body.reasoning_effort is None:
        raise AppError(400, "VALIDATION", "请至少指定模型或思考档位")
    try:
        return update_llm_settings(body.model, body.reasoning_effort)
    except ValueError as exc:
        raise AppError(400, "MODEL_NOT_ALLOWED", str(exc)) from exc
