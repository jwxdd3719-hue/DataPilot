"""进程级模型配置。模型预览与客户端切换共用同一把锁。"""
from app.agents import contract_stamp, model_profile
from app.agents.llm import client_lock, reset_llm_cache
from app.config import settings
from app.services.cache_metrics import emit


def current_llm_settings() -> dict:
    with client_lock:
        return _snapshot()


def _snapshot() -> dict:
    effort = settings.llm_reasoning_effort
    profile = model_profile.require(settings.llm_model)
    return {
        "model": profile.id,
        "provider": profile.provider,
        "reasoning_effort": effort,
        "llm_mode": settings.llm_mode,
        "json_mode": settings.teaching_json_mode,
        "output_budget_tokens": model_profile.output_budget(profile.id, effort, settings.teaching_max_tokens),
        "provider_params": model_profile.effort_params(profile.id, effort),
        "models": model_profile.public_models(settings.teaching_max_tokens, provider=profile.provider),
        # 状态行显示的是当前进程生效的契约；历史材料保留各自的引用，不随这里变化。
        "contract": contract_stamp.ref(),
        "scope": "process",
        "note": "改动仅对当前进程生效，重启后回到 .env 配置。",
    }


def update_llm_settings(model: str | None, effort: str | None) -> dict:
    with client_lock:
        model, effort = model_profile.normalize_endpoint(
            settings.llm_base_url,
            settings.llm_model if model is None else model,
            settings.llm_reasoning_effort if effort is None else effort,
        )
        settings.llm_model = model
        settings.llm_reasoning_effort = effort
        reset_llm_cache()
        contract_stamp.parts(refresh=True)
        emit("application", "settings_llm_changed", model=model, effort=effort)
        return _snapshot()
