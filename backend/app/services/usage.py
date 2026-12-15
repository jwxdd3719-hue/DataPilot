"""会话用量读模型：把每次 Agent 调用记下的 token 计数汇总成上下文占用与费用区间。

未上报的调用（桩模式、provider 没回 usage）计成“未上报”，不会折算成 0 token，
也不会进入费用区间；费用按 model_profile 的表定单价估算，给出峰谷两档。
"""
from sqlalchemy import select

from app.agents import model_profile
from app.config import settings
from app.db import models as m

TOKEN_FIELDS = ("input_tokens", "cache_hit_tokens", "cache_miss_tokens", "output_tokens", "reasoning_tokens")
CALL_FIELDS = ("llm_calls", "model", "effort", "turn_id", "created_at", *TOKEN_FIELDS)


def call_rows(db, turn_ids) -> list[dict]:
    if not turn_ids:
        return []
    columns = [getattr(m.LearningAgentCall, name) for name in CALL_FIELDS]
    return [dict(zip(CALL_FIELDS, row)) for row in db.execute(
        select(*columns).where(m.LearningAgentCall.turn_id.in_(turn_ids)).order_by(m.LearningAgentCall.created_at)
    )]


def summarise(rows: list[dict]) -> dict:
    """按调用记录汇总 token 与费用；rows 是 call_rows 产出的字典。"""
    round_trips = reported = unreported = unpriced = 0
    tokens = dict.fromkeys(TOKEN_FIELDS, 0)
    cost = {"off_peak": 0.0, "peak": 0.0}
    priced = 0
    for row in rows:
        calls = row.get("llm_calls") or 0
        round_trips += calls
        if not calls:
            continue  # 该调用没有 provider 往返（桩模式或纯缓存路径）
        if row.get("input_tokens") is None:
            unreported += 1
            continue
        reported += 1
        for field in TOKEN_FIELDS:
            tokens[field] += row.get(field) or 0
        profile = model_profile.resolve(row.get("model") or settings.llm_model)
        if profile is None or profile.rates is None:
            unpriced += 1
            continue
        part = profile.cost_usd(
            cache_hit=row.get("cache_hit_tokens") or 0,
            cache_miss=row.get("cache_miss_tokens") or 0,
            output=row.get("output_tokens") or 0,
        )
        cost["off_peak"] += part["off_peak"]
        cost["peak"] += part["peak"]
        priced += 1
    return {
        "agent_calls": len(rows),
        "llm_round_trips": round_trips,
        "calls_reported": reported,
        "calls_unreported": unreported,
        "calls_unpriced": unpriced,
        "tokens": tokens if reported else None,
        "cost_usd": {"off_peak": round(cost["off_peak"], 6), "peak": round(cost["peak"], 6)} if priced and not unpriced else None,
    }


def usage_summary(db, conversation) -> dict:
    turn_ids = list(db.scalars(select(m.LearningTurn.id).where(m.LearningTurn.project_id == conversation.project_id)))
    rows = call_rows(db, turn_ids)
    last_turn = db.scalar(
        select(m.LearningTurn.id).where(m.LearningTurn.project_id == conversation.project_id)
        .order_by(m.LearningTurn.created_at.desc(), m.LearningTurn.id.desc()).limit(1)
    )
    recent = [row for row in rows if row["turn_id"] == last_turn]
    model = model_profile.require(settings.llm_model)
    used = max((row["input_tokens"] for row in recent if row["input_tokens"] is not None), default=None)
    return {
        "conversation_id": conversation.id,
        "model": model.id,
        "reasoning_effort": settings.llm_reasoning_effort,
        "output_budget_tokens": model_profile.output_budget(model.id, settings.llm_reasoning_effort, settings.teaching_max_tokens),
        "context": {
            "used_tokens": used,
            "limit_tokens": model.context_tokens,
            "ratio": round(used / model.context_tokens, 6) if used is not None else None,
            "turn_id": last_turn,
            "reported": used is not None,
        },
        "turn": summarise(recent),
        "conversation": summarise(rows),
        "note": "上下文占用取本轮最大的一次真实输入 token；未上报的调用不计入费用。",
    }
