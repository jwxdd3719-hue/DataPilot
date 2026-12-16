import json
import time
from datetime import datetime, timedelta, timezone

from app.agents.llm import StubClient
from app.agents.teaching import TeachingReply
from app.db.models import LearningEvidence
from app.services.learner_profile import preferences, summarize
from tests.test_conversation import scene, send, wait
from tests.test_single_v135 import unified

URL = "/api/learning/profile"
SKILL = "SQL 分组聚合"


def test_product_practice_catalog(client, unified):
    from typing import get_args
    from app.services.learner_profile import REVIEW_TARGETS, Skill, domain_of
    h, _, _, _ = unified
    data = client.get(URL, headers=h).json()
    assert data["skills"] == data["untested"] == []
    labels = []
    for domain in data["domains"]:
        for entry in domain["catalog"]:
            assert domain_of(entry["skill"]) == domain["name"]
            assert REVIEW_TARGETS[entry["review_prompt"]] == entry["skill"]
            assert entry["scenario"] in entry["review_prompt"]
            labels.append(entry["skill"])
    assert sorted(labels) == sorted(get_args(Skill))
    assert client.delete(URL + "/skills/A%2FB%20实验设计", headers=h).status_code == 200


def test_business_practice_routes_and_records_selected_skill(client, unified, monkeypatch):
    h, _, _, original = unified

    def grade(self, messages):
        data = json.loads(original(self, messages))
        if "primary_domain" in data and "当前动作：feedback" in messages[0]["content"]:
            data["assessment"] = {"skill": "假设检验", "outcome": "正确"}
        return json.dumps(data, ensure_ascii=False)

    monkeypatch.setattr(StubClient, "chat", grade)
    domains = client.get(URL, headers=h).json()["domains"]
    for domain, label, agent in zip(domains, ["SQL 留存分析", "R 用户分层", "A/B 实验设计"],
                                    ["sql", "r", "statistics"]):
        task = next(i for i in domain["catalog"] if i["skill"] == label)
        send(client, h, task["review_prompt"], "practice", architecture="single")
        exercise = wait(client, h)["materials"][-1]
        assert exercise["creator_agent"] == agent
        send(client, h, "我的解法", "feedback", material_id=exercise["id"], architecture="single")
        assert wait(client, h)["turns"][-1]["status"] == "completed"
        skills = client.get(URL, headers=h).json()["skills"]
        assert any(s["skill"] == label and s["correct"] == 1 for s in skills)
    after = client.delete(URL + "/skills/A%2FB%20实验设计", headers=h).json()
    assert {s["skill"] for s in after["skills"]} == {"SQL 留存分析", "R 用户分层"}


def test_review_intervals_and_lapses():
    start = datetime(2026, 1, 1, 18, tzinfo=timezone.utc)
    events = []

    def add(day, result="正确", key=None):
        events.append(LearningEvidence(skill=SKILL, exercise_id=key or str(len(events)),
                                      created_at=start + timedelta(days=day), outcome=result,
                                      cause="遗漏条件" if result == "错误" else None))

    def item(day):
        return summarize(events, start.date() + timedelta(days=day + 1))["skills"][0]

    add(0)
    assert str(item(0)["due"]) == "2026-01-05"
    add(0)
    assert not item(2)["due_now"] and item(3)["due_now"]
    add(3)
    assert item(3)["spaced_attempts"] == 2
    assert item(4)["retention"] > item(9)["retention"]
    assert not item(9)["due_now"] and item(10)["due_now"]
    assert item(21)["level"] == "待重新确认"
    add(17)
    assert item(17)["half_life"] > 30
    add(18, "错误", "same")
    add(18, "正确", "same")
    assert item(19)["due_now"] and item(19)["level"] == "需巩固"
    add(19, "错误")
    add(20, "提示后答对")
    assert item(21)["due_now"] and item(21)["correct"] == 4
    assert item(21)["causes"] == {"遗漏条件": 2}
    add(20)
    assert item(21)["due_now"] and item(21)["level"] == "需巩固"
    add(21)
    assert not item(21)["due_now"] and item(24)["due_now"]


def test_only_explicit_durable_preferences_and_valid_labels():
    assert preferences("这次请先举例。以后不要详细讲。假设我喜欢简洁。") == {}
    assert preferences("我习惯先举例，分步讲解。以后简洁一点。") == {
        "顺序": "先举例", "节奏": "分步讲解", "详略": "简明"}
    result = TeachingReply(mode="code_tutor", topic="SQL", reply="正常",
                           assessment={"skill": "学生的私有原文", "outcome": "正确"})
    assert result.assessment is None


def test_profile_across_sessions_and_deletion(client, scene, monkeypatch):
    h, other, seen = scene
    original = StubClient.chat

    def grade(self, messages):
        data = json.loads(original(self, messages))
        if "AGENT:sql" in messages[0]["content"]:
            data["assessment"] = {"skill": SKILL, "outcome": "错误", "cause": "分组粒度错误"}
        return json.dumps(data, ensure_ascii=False)

    monkeypatch.setattr(StubClient, "chat", grade)
    send(client, h, "以后先举例。仅本题的私有表名 SecretTable")
    first = wait(client, h)["id"]
    send(client, h, "SQL 分组练习", "practice")
    mid = wait(client, h)["materials"][0]["id"]
    assert client.get(URL, headers=h).json()["skills"] == []
    for _ in range(2):
        send(client, h, "select count(*) from SecretTable", "feedback", material_id=mid)
        assert wait(client, h)["turns"][-1]["status"] == "completed"
    data = client.get(URL, headers=h).json()
    assert data["skills"][0]["attempts"] == 1
    assert data["skills"][0]["causes"] == {"分组粒度错误": 1}
    assert data["preferences"] == {"顺序": "先举例"}
    assert not client.get(URL, headers=other).json()["skills"]
    assert client.delete(URL + "/skills/" + SKILL, headers=other).status_code == 200
    second = client.post("/api/learning/conversations", headers=h, json={}).json()["id"]
    seen.clear()
    path = "/api/learning/conversations/" + second
    client.post(path + "/turns", headers=h, json={"client_id": "other", "text": "SQL 分组"})
    for _ in range(200):
        if client.get(path, headers=h).json()["turns"][-1]["status"] != "processing":
            break
        time.sleep(.03)
    assert len(seen) >= 2
    assert all("分组粒度错误" in str(m) and "先举例" in str(m) for m in seen)
    assert "SecretTable" not in str(seen)
    assert client.delete("/api/learning/conversations/" + first, headers=h).status_code == 204
    after = client.get(URL, headers=h).json()
    assert after["skills"] == [] and after["preferences"] == {}


def test_hint_answer_and_manual_controls(client, scene, monkeypatch):
    h, _, _ = scene
    original = StubClient.chat
    def grade(self, messages):
        data = json.loads(original(self, messages))
        data["assessment"] = {"skill": SKILL, "outcome": "正确"}
        return json.dumps(data, ensure_ascii=False)
    monkeypatch.setattr(StubClient, "chat", grade)
    for action in ("hint", "answer"):
        send(client, h, "SQL 分组练习", "practice")
        mid = wait(client, h)["materials"][-1]["id"]
        client.post(f"/api/learning/materials/{mid}/{action}", headers=h)
        wait(client, h)
        send(client, h, "按班级分组，统计人数", "feedback", material_id=mid)
        wait(client, h)
    item = client.get(URL, headers=h).json()["skills"][0]
    assert item["attempts"] == 1 and item["correct"] == 0 and item["outcome"] == "提示后答对"
    patch = lambda val: client.patch(URL + "/preferences", headers=h, json={"key": "详略", "value": val})
    assert patch("详细").json()["preferences"] == {"详略": "详细"}
    assert patch("自由文本").status_code == 400
    assert patch(None).json()["preferences"] == {}
    assert client.delete(URL + "/skills/" + SKILL, headers=h).json()["skills"] == []


def test_single_teacher_review_preserves_target(client, unified, monkeypatch):
    h, _, _, original = unified
    labels = iter(["SQL 空值", "缺失值处理"])

    def grade(self, messages):
        data = json.loads(original(self, messages))
        if "primary_domain" in data and "当前动作：feedback" in messages[0]["content"]:
            data["assessment"] = {"skill": next(labels), "outcome": "正确"}
        return json.dumps(data, ensure_ascii=False)

    monkeypatch.setattr(StubClient, "chat", grade)
    prompt = "SQL 空值练习"
    for count in (1, 2):
        send(client, h, prompt, "practice", architecture="single")
        mid = wait(client, h)["materials"][-1]["id"]
        send(client, h, "WHERE x IS NULL", "feedback", material_id=mid, architecture="single")
        assert wait(client, h)["turns"][-1]["status"] == "completed"
        item, = client.get(URL, headers=h).json()["skills"]
        assert item["skill"] == "SQL 空值" and item["correct"] == count
        prompt = item["review_prompt"]
