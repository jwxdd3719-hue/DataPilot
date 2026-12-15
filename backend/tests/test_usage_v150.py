"""V1.5.0 用量观测回归：调用级 token 落库、费用区间、上下文占用与未上报口径。"""
import uuid

from sqlalchemy import select

from app.agents import model_profile, orchestrator
from app.config import settings
from app.db import models as m
from app.db.base import SessionLocal
from app.services.cache_metrics import accumulate_usage
from app.services.usage import summarise
from tests.test_conversation import scene, send, wait  # noqa: F401


def call_row(**overrides):
    row = {"llm_calls": 1, "model": "deepseek-flash", "effort": "off", "turn_id": "t1",
           "input_tokens": 1000, "cache_hit_tokens": 600, "cache_miss_tokens": 400,
           "output_tokens": 200, "reasoning_tokens": 0}
    row.update(overrides)
    return row


def expected_cost(rows):
    """逐条按表定单价折算再累加，和 summarise 的口径一致（不在这里重复实现单价）。"""
    parts = [model_profile.require(row["model"]).cost_usd(
        cache_hit=row["cache_hit_tokens"], cache_miss=row["cache_miss_tokens"], output=row["output_tokens"])
        for row in rows]
    return {"off_peak": round(sum(part["off_peak"] for part in parts), 6),
            "peak": round(sum(part["peak"] for part in parts), 6)}


def test_recorded_persists_round_trips_and_model_marks(client, scene):
    h, _, _ = scene
    with SessionLocal() as db:
        project_id = db.get(m.LearningConversation, client.post("/api/learning/conversation", headers=h).json()["id"]).project_id
        turn = m.LearningTurn(project_id=project_id, client_id=str(uuid.uuid4()), text="用量", status="completed")
        db.add(turn)
        db.commit()
        turn_id = turn.id
    round_trips = []

    def fn():
        round_trips.append(1)
        accumulate_usage({"input_tokens": 1200, "cache_hit_tokens": 900, "cache_miss_tokens": 300,
                          "output_tokens": 150, "reasoning_tokens": 40})
        if len(round_trips) == 1:
            # 解析失败重试的第二次往返记在同一次调用上，不能被后一次覆盖。
            accumulate_usage({"input_tokens": 1300, "cache_hit_tokens": 900, "cache_miss_tokens": 400,
                              "output_tokens": 170, "reasoning_tokens": 60})
        return {"ok": True}

    orchestrator.recorded(turn_id, "usage_probe", "single", "用量探针", fn)
    with SessionLocal() as db:
        call = db.scalar(select(m.LearningAgentCall).where(
            m.LearningAgentCall.turn_id == turn_id, m.LearningAgentCall.slot == "usage_probe"))
        assert call.llm_calls == 2 and call.model == settings.llm_model and call.effort == settings.llm_reasoning_effort
        assert call.input_tokens == 2500 and call.cache_hit_tokens == 1800 and call.cache_miss_tokens == 700
        assert call.output_tokens == 320 and call.reasoning_tokens == 100
        db.delete(call)
        db.delete(db.get(m.LearningTurn, turn_id))
        db.commit()


def test_summarise_separates_reported_unreported_and_unpriced():
    both = summarise([call_row(), call_row(llm_calls=2)])
    assert both["agent_calls"] == 2 and both["llm_round_trips"] == 3
    assert both["tokens"]["input_tokens"] == 2000 and both["calls_reported"] == 2
    assert both["cost_usd"] == expected_cost([call_row(), call_row()])
    mixed = summarise([call_row(), call_row(model="deepseek-v4-pro")])
    assert mixed["cost_usd"] == expected_cost([call_row(), call_row(model="deepseek-v4-pro")])
    assert summarise([call_row(input_tokens=None)]) == {
        "agent_calls": 1, "llm_round_trips": 1, "calls_reported": 0, "calls_unreported": 1,
        "calls_unpriced": 0, "tokens": None, "cost_usd": None,
    }
    idle = summarise([call_row(llm_calls=0)])
    assert idle == {"agent_calls": 1, "llm_round_trips": 0, "calls_reported": 0, "calls_unreported": 0,
                    "calls_unpriced": 0, "tokens": None, "cost_usd": None}
    assert summarise([call_row(model="removed-model-2026")])["calls_unpriced"] == 1
    assert summarise([])["cost_usd"] is None


def test_stub_turn_reports_usage_as_unobserved_instead_of_zero_tokens(client, scene):
    h, _, _ = scene
    cid = client.post("/api/learning/conversation", headers=h).json()["id"]
    send(client, h, "SQL 聚合")
    state = wait(client, h)
    usage = client.get(f"/api/learning/conversations/{cid}/usage", headers=h).json()
    assert usage["model"] == settings.llm_model and usage["reasoning_effort"] == settings.llm_reasoning_effort
    assert usage["output_budget_tokens"] == model_profile.output_budget(
        settings.llm_model, settings.llm_reasoning_effort, settings.teaching_max_tokens)
    assert usage["conversation"]["agent_calls"] >= 1 and usage["conversation"]["llm_round_trips"] == 0
    assert usage["conversation"]["tokens"] is None and usage["conversation"]["cost_usd"] is None
    assert usage["context"] == {
        "used_tokens": None,
        "limit_tokens": model_profile.require(settings.llm_model).context_tokens,
        "ratio": None, "turn_id": state["turns"][-1]["id"], "reported": False,
    }


def test_usage_endpoint_takes_the_largest_real_input_and_separates_turn_from_total(client, scene):
    h, _, _ = scene
    cid = client.post("/api/learning/conversation", headers=h).json()["id"]
    send(client, h, "SQL 聚合")
    state = wait(client, h)
    turn_id = state["turns"][-1]["id"]
    with SessionLocal() as db:
        calls = db.scalars(select(m.LearningAgentCall).where(
            m.LearningAgentCall.turn_id == turn_id).order_by(m.LearningAgentCall.created_at)).all()
        assert len(calls) >= 2
        # 每个节点的上下文规模递增：占用取本轮最大的一次真实输入 token，而不是求和。
        seeded = [{"input_tokens": 3000 * (i + 1), "cache_hit_tokens": 2000 * (i + 1),
                   "cache_miss_tokens": 1000, "output_tokens": 200 * (i + 1), "reasoning_tokens": 100}
                  for i in range(len(calls))]
        for call, tokens in zip(calls, seeded):
            call.llm_calls, call.model, call.effort = 1, "deepseek-flash", "medium"
            for key, value in tokens.items():
                setattr(call, key, value)
        db.commit()
    usage = client.get(f"/api/learning/conversations/{cid}/usage", headers=h).json()
    assert usage["context"]["used_tokens"] == seeded[-1]["input_tokens"]
    assert usage["context"]["ratio"] == round(
        seeded[-1]["input_tokens"] / usage["context"]["limit_tokens"], 6) and usage["context"]["reported"] is True
    rows = [call_row(**tokens) for tokens in seeded]
    assert usage["turn"] == {"agent_calls": len(calls), "llm_round_trips": len(calls), "calls_reported": len(calls),
                             "calls_unreported": 0, "calls_unpriced": 0,
                             "tokens": {field: sum(row[field] for row in rows) for field in
                                        ("input_tokens", "cache_hit_tokens", "cache_miss_tokens",
                                         "output_tokens", "reasoning_tokens")},
                             "cost_usd": expected_cost(rows)}
    assert usage["conversation"] == usage["turn"]
    send(client, h, "再问一次")
    second = wait(client, h)
    usage = client.get(f"/api/learning/conversations/{cid}/usage", headers=h).json()
    assert usage["context"]["turn_id"] == second["turns"][-1]["id"]
    # 本轮没有真实上报就照实说未上报，累计值仍停在已上报的那一轮。
    assert usage["context"]["used_tokens"] is None and usage["context"]["reported"] is False
    assert usage["turn"]["llm_round_trips"] == 0 and usage["turn"]["tokens"] is None
    assert usage["conversation"]["tokens"]["input_tokens"] == sum(row["input_tokens"] for row in rows)


def test_usage_endpoint_requires_ownership(client, scene):
    h, bob, _ = scene
    cid = client.post("/api/learning/conversation", headers=h).json()["id"]
    assert client.get(f"/api/learning/conversations/{cid}/usage", headers=bob).status_code == 404
    assert client.get(f"/api/learning/conversations/{cid}/usage").status_code == 401
    assert client.get("/api/learning/conversations/nope/usage", headers=h).status_code == 404
