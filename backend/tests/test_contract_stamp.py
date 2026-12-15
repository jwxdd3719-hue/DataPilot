"""契约指纹回归：同实现同指纹，规则或开关变化必须可归因，且不含密钥与学生内容。"""
import json

import pytest

from app.agents import contract_stamp, teaching_policy
from app.config import settings
from app.db import models as m
from app.db.base import SessionLocal
from tests.test_conversation import scene, send, wait

COMPONENTS = {"system", "rules", "master", "prepare", "private_rules", "roles", "few_shot",
              "turn_memory", "learner_profile", "forgetting", "learning_topics", "policy_code", "sql_context_code", "single_code", "orchestrator_code", "schemas", "settings"}


def test_stamp_components_and_fingerprint_are_compact_and_secret_free():
    stamp = contract_stamp.stamp(refresh=True)
    assert stamp["v"] == contract_stamp.SCHEMA_VERSION
    assert set(stamp["parts"]) == COMPONENTS
    assert all(len(value) == 8 for value in stamp["parts"].values())
    assert stamp["fp"] == contract_stamp.fingerprint() == contract_stamp.ref()["fp"]
    assert set(contract_stamp.ref()) == {"v", "fp"}
    text = json.dumps(stamp, ensure_ascii=False)
    for field in contract_stamp.SECRET_FIELDS:
        value = getattr(settings, field, "")
        assert not value or value not in text


def test_same_input_gives_same_fingerprint():
    first = contract_stamp.stamp(refresh=True)
    second = contract_stamp.stamp()
    assert second["fp"] == first["fp"] and contract_stamp.diff(first, second) == []


@pytest.mark.parametrize("component,patch", [
    ("rules", lambda monkeypatch: monkeypatch.setattr(
        teaching_policy, "RULES", teaching_policy.RULES + " 只用于指纹测试的额外约束。")),
    ("settings", lambda monkeypatch: monkeypatch.setattr(
        settings, "teaching_r_few_shot_enabled", not settings.teaching_r_few_shot_enabled)),
])
def test_rule_or_switch_change_moves_fingerprint(monkeypatch, component, patch):
    before = contract_stamp.stamp(refresh=True)
    patch(monkeypatch)
    after = contract_stamp.stamp(refresh=True)
    try:
        assert after["fp"] != before["fp"]
        assert contract_stamp.diff(before, after) == [component]
    finally:
        monkeypatch.undo()
        contract_stamp.parts(refresh=True)


def test_generated_material_freezes_its_contract_reference(client, scene):
    h, _, _ = scene
    send(client, h, "R练习", "practice")
    state = wait(client, h)
    public = state["materials"][0]
    assert "contract" not in public["content"]
    assert "contract" not in json.dumps(state, ensure_ascii=False)
    with SessionLocal() as db:
        material = db.get(m.LearningMaterial, public["id"])
        reference = material.private_data["contract"]
        assert set(reference) == {"v", "fp"} and reference["fp"] == contract_stamp.fingerprint()
        assert material.private_data["answer"] and material.private_data["creator_agent"] == "r"


def test_turn_metrics_record_fingerprint_without_student_text(client, scene):
    h, _, _ = scene
    send(client, h, "R 分组里 exclude 缺失值怎么算")
    state = wait(client, h)
    turn = state["turns"][-1]
    path = settings.storage_dir / "metrics" / "cache.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    stamped = [row for row in rows if row.get("event") == "contract_fp" and row.get("turn_id") == turn["id"]]
    assert len(stamped) == 1
    assert stamped[0]["fp"] == contract_stamp.fingerprint() and stamped[0]["action"] == turn["action"]
    assert turn["text"] not in json.dumps(stamped[0], ensure_ascii=False)
