import asyncio
import json
from contextlib import contextmanager
from types import SimpleNamespace

from app.agents.llm import RealClient
from app.services import learning_stream
from app.services.cache_metrics import usage_scope
from tests.test_conversation import scene
from tests.test_sessions_v150 import send_in, session, wait_in


def test_live_public_preview_handles_split_json_and_omits_private_fields(monkeypatch):
    turn_id = "preview-unit"
    monkeypatch.setattr(learning_stream, "_turn_pending", lambda _: False)

    async def run():
        learning_stream.start(turn_id)
        stream = learning_stream.events(turn_id)
        try:
            assert (await anext(stream)).startswith(":")
            publish = learning_stream.reply_preview(turn_id, 100)
            publish('{"exercise":{"answer":"PRIVATE","reply":"NESTED"},"reply":"先看 \\u')
            await asyncio.sleep(0.09)
            publish('{"exercise":{"answer":"PRIVATE","reply":"NESTED"},"reply":"先看 \\u6570')
            preview = json.loads((await anext(stream)).removeprefix("data: "))
            assert preview == {"type": "preview", "text": "先看 数"}
            learning_stream.clear(turn_id)
            assert json.loads((await anext(stream)).removeprefix("data: ")) == {"type": "preview", "text": ""}
            learning_stream.finish(turn_id)
            assert json.loads((await anext(stream)).removeprefix("data: ")) == {"type": "done"}
        finally:
            await stream.aclose()
            learning_stream.finish(turn_id)

    asyncio.run(run())


def test_deepseek_stream_keeps_json_usage_and_excludes_reasoning(monkeypatch):
    from evalhub.spend import patch_billing

    client = RealClient.__new__(RealClient)
    client._model, client._effort = "deepseek-flash", "medium"
    recorded = []
    billing_events = []
    usage = {"prompt_tokens": 9, "prompt_cache_hit_tokens": 4, "prompt_cache_miss_tokens": 5,
             "completion_tokens": 8, "completion_tokens_details": {"reasoning_tokens": 3}}

    def chunk(content, *, reason=None, tokens=None):
        return SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(content=content, reasoning_content="internal"),
                                     finish_reason=reason)],
            usage=SimpleNamespace(model_dump=lambda **_: tokens) if tokens else None,
        )

    @contextmanager
    def create(**request):
        billing_events.append("provider")
        recorded.append(request)
        yield iter([chunk(None), chunk('{"reply":"先'), chunk('看"}'), chunk(None, reason="stop", tokens=usage)])

    client._llm = SimpleNamespace(client=SimpleNamespace(create=create))
    monkeypatch.setattr("app.agents.llm.settings.teaching_json_mode", True)
    parts = []
    restore_billing = patch_billing(SimpleNamespace(
        guard=lambda: billing_events.append("guard"),
        mark=lambda: 0,
        record=lambda **_: billing_events.append("record"),
    ))
    try:
        with usage_scope() as counts:
            raw = client.stream_json([{"role": "user", "content": "JSON"}], parts.append)
    finally:
        restore_billing()
    assert billing_events == ["guard", "provider", "record"]
    assert parts == ['{"reply":"先', '{"reply":"先看"}']
    assert json.loads(raw) == {"reply": "先看"}
    assert recorded[0]["response_format"] == {"type": "json_object"}
    assert recorded[0]["stream"] and recorded[0]["stream_options"] == {"include_usage": True}
    assert (counts["calls"], counts["input_tokens"], counts["cache_hit_tokens"], counts["reasoning_tokens"]) == (1, 9, 4, 3)


def test_stream_reconnect_and_conversation_ownership(client, scene):
    alice, bob, _ = scene
    conversation_id = session(client, alice)
    other_session = session(client, alice)
    turn = send_in(client, conversation_id, alice).json()
    final = wait_in(client, conversation_id, alice)["turns"][-1]
    assert final["id"] == turn["id"] and final["status"] == "completed"
    path = f"/api/learning/conversations/{conversation_id}/turns/{turn['id']}/events"
    assert client.get(path, headers=bob).status_code == 404
    assert client.get(path.replace(conversation_id, other_session), headers=alice).status_code == 404
    response = client.get(path, headers=alice)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert 'data: {"type": "done"}' in response.text
