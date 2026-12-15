"""V1.5.0 模型档位回归：白名单校验、档位→provider 参数映射、分档输出预算、指纹与设置接口。

这里的绑定用例走 httpx MockTransport，不发真实请求，但断言的是最终落到
/chat/completions 的请求体：thinking 必须以 extra_body 送达，作为普通 kwarg
会被 openai SDK 判成未知参数并抛 TypeError，而这类错误在 stub 模式下不会暴露。
"""
import json

import httpx
import pytest
from langchain_openai import ChatOpenAI

from app.agents import contract_stamp, llm, model_profile
from app.config import settings
from tests.conftest import auth_header

ALIAS_OF = dict(model_profile.ALIASES)


def _completion_body(*, reasoning_tokens):
    usage = {
        "prompt_tokens": 10,
        "completion_tokens": 4,
        "total_tokens": 14,
        "prompt_tokens_details": {"cached_tokens": 2},
    }
    if reasoning_tokens is not None:
        usage["completion_tokens_details"] = {"reasoning_tokens": reasoning_tokens}
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 1,
        "model": "deepseek-flash",
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": '{"ok":true}'},
            "finish_reason": "stop",
        }],
        "usage": usage,
    }


@pytest.fixture()
def wire(monkeypatch):
    """call(effort, path=...) → (落到 provider 的请求体, provider 事件)。"""
    monkeypatch.setattr(settings, "cache_metrics_enabled", True)
    metrics = settings.storage_dir / "metrics" / "cache.jsonl"
    metrics.parent.mkdir(parents=True, exist_ok=True)

    def call(effort, path="chat_json"):
        # off 档预算沿用 settings，这里固定成 V1.5.0 实测时的那一份，断言与默认值解耦。
        monkeypatch.setattr(settings, "teaching_max_tokens", 8192)
        thinking = effort != "off"
        captured = []

        def handler(request):
            captured.append(json.loads(request.content.decode()))
            return httpx.Response(
                200,
                json=_completion_body(reasoning_tokens=3 if thinking else None),
                headers={"content-type": "application/json"},
            )

        metrics.write_text("", encoding="utf-8")
        monkeypatch.setattr(settings, "llm_reasoning_effort", effort)
        client = llm.RealClient()
        client._llm = ChatOpenAI(
            base_url=settings.llm_base_url, api_key="fake", model=client._model, temperature=0,
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        )
        getattr(client, path)([{"role": "user", "content": "讲讲中位数"}])
        events = [json.loads(line) for line in metrics.read_text(encoding="utf-8").splitlines() if line.strip()]
        return captured[0], events[-1]

    return call


def test_allowlist_accepts_only_known_models_and_normalises_aliases():
    assert set(model_profile.MODELS) == {"deepseek-flash", "deepseek-v4-pro", "deepseek-v4.1-flash"}
    for alias, target in ALIAS_OF.items():
        assert model_profile.normalize(alias, "off") == (target, "off")
    with pytest.raises(ValueError, match="白名单"):
        model_profile.require("gpt-4o")
    with pytest.raises(ValueError, match="思考档位"):
        model_profile.normalize("deepseek-flash", "ultra")


def test_off_tier_disables_thinking_explicitly_without_reasoning_effort():
    params = model_profile.effort_params("deepseek-flash", "off")
    assert params == {"thinking": {"type": "disabled"}}
    assert "reasoning_effort" not in params  # 单独发 reasoning_effort:none 会产出畸形 JSON


@pytest.mark.parametrize("effort,expected", [("low", "low"), ("medium", "high"), ("high", "max")])
def test_thinking_tiers_map_to_provider_effort(effort, expected):
    assert model_profile.effort_params("deepseek-flash", effort) == {
        "thinking": {"type": "enabled"}, "reasoning_effort": expected
    }


@pytest.mark.parametrize("effort,budget", [("off", 8192), ("low", 16384), ("medium", 32768), ("high", 65536)])
def test_output_budget_grows_with_tier_and_never_exceeds_model_cap(wire, effort, budget):
    body, _ = wire(effort)
    assert body["max_completion_tokens"] == budget
    cap = model_profile.MODELS["deepseek-flash"].max_output_tokens
    assert budget <= cap
    assert model_profile.output_budget("deepseek-flash", "off", 500_000) == cap


def test_json_mode_and_thinking_travel_on_the_wire(wire):
    off_body, off_event = wire("off")
    assert off_body["thinking"] == {"type": "disabled"} and "reasoning_effort" not in off_body
    assert off_body["response_format"] == {"type": "json_object"}
    high_body, high_event = wire("high")
    assert high_body["thinking"] == {"type": "enabled"} and high_body["reasoning_effort"] == "max"
    assert off_event["effort"] == "off" and off_event["thinking"] == "disabled"
    assert off_event["reasoning_tokens"] is None and off_event["max_tokens"] == 8192
    assert high_event["effort"] == "high" and high_event["thinking"] == "enabled"
    assert high_event["reasoning_tokens"] == 3 and high_event["max_tokens"] == 65536
    for event in (off_event, high_event):
        assert event["layer"] == "provider" and event["model"] == "deepseek-flash"
        assert event["json_mode"] is True and event["finish_reason"] == "stop"
        assert event["cache_hit_tokens"] == 2 and event["cache_miss_tokens"] == 8


def test_plain_chat_path_also_pins_the_tier(wire):
    body, event = wire("off", path="chat")
    assert body["thinking"] == {"type": "disabled"}
    assert "response_format" not in body and event["json_mode"] is False


def test_reasoning_effort_is_part_of_the_contract_fingerprint(monkeypatch):
    monkeypatch.setattr(settings, "llm_reasoning_effort", "off")
    before = contract_stamp.stamp(refresh=True)
    monkeypatch.setattr(settings, "llm_reasoning_effort", "medium")
    after = contract_stamp.stamp(refresh=True)
    try:
        assert contract_stamp.diff(before, after) == ["settings"]
        assert after["settings"]["llm_reasoning_effort"] == "medium"
    finally:
        monkeypatch.undo()
        contract_stamp.parts(refresh=True)


def test_models_endpoint_lists_allowlist_and_current_selection(client, user_tokens):
    h = auth_header(user_tokens["alice@example.com"])
    body = client.get("/api/learning/models", headers=h).json()
    assert [item["id"] for item in body["models"]] == ["deepseek-flash", "deepseek-v4-pro"]
    assert body["model"] == settings.llm_model and body["reasoning_effort"] == settings.llm_reasoning_effort
    assert all({"id", "efforts", "context_tokens", "rates_per_million_usd"} <= set(item) for item in body["models"])
    flash = next(item for item in body["models"] if item["id"] == "deepseek-flash")
    # 状态行与设置面板直接消费后端给出的档位映射，前端不再复制一套规则。
    assert set(flash["effort_preview"]) == set(model_profile.EFFORTS)
    assert flash["effort_preview"]["off"] == {
        "provider_params": {"thinking": {"type": "disabled"}}, "output_budget_tokens": settings.teaching_max_tokens}
    assert (flash["effort_preview"]["low"]["output_budget_tokens"]
            < flash["effort_preview"]["high"]["output_budget_tokens"])
    assert body["contract"] == {"v": contract_stamp.SCHEMA_VERSION, "fp": contract_stamp.fingerprint()}
    assert client.get("/api/learning/models").status_code == 401


def test_settings_patch_normalises_and_rejects_unknown_model(client, user_tokens):
    h = auth_header(user_tokens["alice@example.com"])
    assert client.patch("/api/settings/llm", json={"model": "gpt-4o"}, headers=h).status_code == 400
    assert client.patch("/api/settings/llm", json={"reasoning_effort": "ultra"}, headers=h).status_code == 400
    assert client.patch("/api/settings/llm", json={}, headers=h).status_code == 400
    assert client.patch("/api/settings/llm", json={"reasoning_effort": "low"}).status_code == 401
    before = (settings.llm_model, settings.llm_reasoning_effort)
    before_fp = contract_stamp.stamp(refresh=True)["fp"]
    other = "low" if before[1] != "low" else "high"  # 目标档位必须与当前生效档位不同，否则指纹不会变
    try:
        out = client.patch(
            "/api/settings/llm", json={"model": "deepseek-v4-flash", "reasoning_effort": other}, headers=h
        ).json()
        assert out["model"] == "deepseek-flash" and out["reasoning_effort"] == other
        assert out["output_budget_tokens"] == model_profile.output_budget("deepseek-flash", other, settings.teaching_max_tokens)
        assert settings.llm_reasoning_effort == other
        assert contract_stamp.stamp(refresh=True)["fp"] != before_fp
        assert client.get("/api/learning/models", headers=h).json()["model"] == "deepseek-flash"
    finally:
        client.patch("/api/settings/llm", json={"model": before[0], "reasoning_effort": before[1]}, headers=h)
        contract_stamp.parts(refresh=True)
    assert (settings.llm_model, settings.llm_reasoning_effort) == before
    assert contract_stamp.stamp(refresh=True)["fp"] == before_fp


@pytest.mark.parametrize("effort, expected", [
    ("off", {"enable_thinking": False}),
    ("low", {"enable_thinking": True, "reasoning_effort": "high"}),
    ("medium", {"enable_thinking": True, "reasoning_effort": "high"}),
    ("high", {"enable_thinking": True, "reasoning_effort": "max"}),
])
def test_bailian_wire_and_settings(monkeypatch, wire, effort, expected):
    from app.api.settings import current_llm_settings
    from app.services.usage import summarise

    monkeypatch.setattr(settings, "llm_base_url", model_profile.BAILIAN_URL)
    monkeypatch.setattr(settings, "llm_model", model_profile.BAILIAN_FLASH)
    request, event = wire(effort)
    info = current_llm_settings()
    assert [item["id"] for item in info["models"]] == [request["model"]] == ["deepseek-v4.1-flash"]
    assert info["provider_params"] == expected
    assert {k: request[k] for k in expected} == expected
    assert "thinking" not in request
    assert event["thinking"] == ("disabled" if effort == "off" else "enabled")
    assert "fake" not in json.dumps(info)
    with pytest.raises(ValueError, match="不匹配"):
        model_profile.normalize_endpoint(settings.llm_base_url, "deepseek-v4-pro", effort)
    totals = summarise([{"model": settings.llm_model, "llm_calls": 1, "input_tokens": 4}])
    assert totals["tokens"]["input_tokens"] == 4
    assert totals["cost_usd"] is None
