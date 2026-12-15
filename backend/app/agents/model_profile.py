"""模型档案白名单：可选模型、能力与思考档位参数在这里固定，任意ID不会透传给 provider。

设计约束：
- 思考档位用统一的 off/low/medium/high 三档语义，再按 provider 映射到实际参数；
- DeepSeek 直连关闭思考必须显式发 thinking:{type:"disabled"}，只发 reasoning_effort:"none" 会产出畸形 JSON；
- 思考档需要更大的输出预算，否则 content 被截空、JSON 解析失败。
"""
from __future__ import annotations

from dataclasses import dataclass

EFFORTS = ("off", "low", "medium", "high")

# 档位 → provider 参数；reasoning_effort 值取自 DeepSeek 实际接受的 low/high/max。
_EFFORT_PARAMS: dict[str, dict] = {
    "off": {"thinking": {"type": "disabled"}},
    "low": {"thinking": {"type": "enabled"}, "reasoning_effort": "low"},
    "medium": {"thinking": {"type": "enabled"}, "reasoning_effort": "high"},
    "high": {"thinking": {"type": "enabled"}, "reasoning_effort": "max"},
}

# 思考档的输出预算（token）；off 档沿用 settings.teaching_max_tokens。
_EFFORT_BUDGET = {"low": 16384, "medium": 32768, "high": 65536}

_PEAK_MULTIPLIER = 2.0


@dataclass(frozen=True)
class ModelProfile:
    id: str
    label: str
    family: str
    thinking: bool
    vision: bool
    json_mode: bool
    context_tokens: int
    max_output_tokens: int
    rates: dict | None  # 每百万 token 美元：{"off_peak": {"hit","miss","output"}}

    provider: str = "DeepSeek"

    @property
    def efforts(self) -> tuple[str, ...]:
        return EFFORTS if self.thinking else ("off",)

    def cost_usd(self, *, cache_hit: int = 0, cache_miss: int = 0, output: int = 0) -> dict:
        """按表定单价折算费用区间；reasoning token 已含在 completion 计费内。"""
        if self.rates is None:
            raise ValueError("该模型没有美元费率，请以服务商账单为准")
        off_peak = self.rates["off_peak"]
        low = (off_peak["hit"] * cache_hit + off_peak["miss"] * cache_miss + off_peak["output"] * output) / 1_000_000
        return {"off_peak": round(low, 6), "peak": round(low * _PEAK_MULTIPLIER, 6)}

    def public(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "family": self.family,
            "thinking": self.thinking,
            "vision": self.vision,
            "json_mode": self.json_mode,
            "context_tokens": self.context_tokens,
            "max_output_tokens": self.max_output_tokens,
            "efforts": list(self.efforts),
            "rates_per_million_usd": self.rates,
        }


_FLASH_RATES = {"off_peak": {"hit": 0.003, "miss": 0.15, "output": 0.6}}
_PRO_RATES = {"off_peak": {k: round(v * 3.3, 6) for k, v in _FLASH_RATES["off_peak"].items()}}

BAILIAN_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
BAILIAN_FLASH = "deepseek-v4.1-flash"

MODELS: dict[str, ModelProfile] = {
    BAILIAN_FLASH: ModelProfile(
        id=BAILIAN_FLASH, label="DeepSeek V4.1 Flash", family=BAILIAN_FLASH,
        provider="阿里云百炼", thinking=True, vision=True, json_mode=True,
        context_tokens=1_000_000, max_output_tokens=393_216, rates=None,
    ),
    "deepseek-flash": ModelProfile(
        id="deepseek-flash",
        label="DeepSeek V4.1 Flash",
        family="DeepSeek-V4.1-Flash-1017",
        thinking=True,
        vision=True,
        json_mode=True,
        context_tokens=1_000_000,
        max_output_tokens=393_216,
        rates=_FLASH_RATES,
    ),
    "deepseek-v4-pro": ModelProfile(
        id="deepseek-v4-pro",
        label="DeepSeek V4 Pro",
        family="DeepSeek-V4-Pro-0813",
        thinking=True,
        vision=False,  # 官方文档标注不支持视觉，2026-11-22 探测曾成功返回，仍按保守值处理。
        json_mode=True,
        context_tokens=1_000_000,
        max_output_tokens=393_216,
        rates=_PRO_RATES,
    ),
}

# 已下线但仍可能写在 .env 里的别名 → 现役档案。
ALIASES = {"deepseek-v4-flash": "deepseek-flash"}


def resolve(model_id: str) -> ModelProfile | None:
    canonical = ALIASES.get((model_id or "").strip(), (model_id or "").strip())
    return MODELS.get(canonical)


def require(model_id: str) -> ModelProfile:
    profile = resolve(model_id)
    if profile is None:
        raise ValueError(f"模型 {model_id!r} 不在 DataPilot 白名单内（可选：{'、'.join(MODELS)}）")
    return profile


def normalize(model_id: str, effort: str) -> tuple[str, str]:
    """校验并归一化配置组合；非法组合直接抛错，不静默降级。"""
    profile = require(model_id)
    if effort not in EFFORTS:
        raise ValueError(f"思考档位 {effort!r} 无效（可选：{'、'.join(EFFORTS)}）")
    if effort not in profile.efforts:
        raise ValueError(f"模型 {profile.id} 不支持思考档位 {effort}")
    return profile.id, effort


def effort_params(model_id: str, effort: str) -> dict:
    profile, checked = _checked(model_id, effort)
    if not profile.thinking:
        return {}
    if profile.id == BAILIAN_FLASH:
        if checked == "off":
            return {"enable_thinking": False}
        return {"enable_thinking": True, "reasoning_effort": "max" if checked == "high" else "high"}
    return dict(_EFFORT_PARAMS[checked])


def output_budget(model_id: str, effort: str, off_tier: int) -> int:
    profile, checked = _checked(model_id, effort)
    budget = off_tier if checked == "off" else max(off_tier, _EFFORT_BUDGET[checked])
    return min(budget, profile.max_output_tokens)


def _checked(model_id: str, effort: str) -> tuple[ModelProfile, str]:
    canonical, checked = normalize(model_id, effort)
    return MODELS[canonical], checked


def normalize_endpoint(base_url: str, model_id: str, effort: str) -> tuple[str, str]:
    model, effort = normalize(model_id, effort)
    if (base_url.rstrip("/") == BAILIAN_URL) != (model == BAILIAN_FLASH):
        raise ValueError("模型与服务地址不匹配，请检查 LLM_BASE_URL 和 LLM_MODEL")
    return model, effort


def public_models(off_tier: int, *, provider: str | None = None) -> list[dict]:
    """档案连同各档实际参数一起公开，设置面板不需要在前端重复实现档位映射。"""
    models = []
    for profile in MODELS.values():
        if provider and profile.provider != provider:
            continue
        item = profile.public()
        item["effort_preview"] = {
            effort: {
                "provider_params": effort_params(profile.id, effort),
                "output_budget_tokens": output_budget(profile.id, effort, off_tier),
            }
            for effort in profile.efforts
        }
        models.append(item)
    return models
