import json
from datetime import datetime, timedelta, timezone

from app.agents import orchestrator
from app.db.models import LearningConversation, LearningTurn
from app.services.learning import build_context
from app.services.turn_memory import timeline, MAX_CHARS, MAX_EVENTS
from tests.test_conversation import scene


def test_history_is_ordered_scoped_and_survives_window(client, scene, db):
    headers, other, _ = scene
    def project(h):
        return db.get(LearningConversation, client.post("/api/learning/conversation", headers=h).json()["id"]).project_id

    pid = project(headers)
    start = datetime.now(timezone.utc)
    def add(i, text, project_id=pid, status="completed"):
        t = LearningTurn(project_id=project_id, client_id=str(i), text=text, status=status,
                         reply="助手推断", created_at=start + timedelta(seconds=i))
        db.add(t)
        return t

    add(0, "隔离会话", project(other))
    add(1, "初始状态")
    add(2, "保存这个改动")
    add(3, "失败操作", status="error")
    for i in range(4, 14):
        add(i, str(i))
    now = add(14, "核对历史", status="processing")
    add(15, "未来操作")
    db.flush()
    events = [json.loads(e) for e in timeline(db, now)]
    assert [e[0] for e in events] == [1, 2, *range(4, 14)]
    assert events[1][2] == "保存这个改动"
    messages = build_context(db, now, private=False)
    evidence = messages[-2]["content"]
    assert "保存这个改动" in evidence and "助手推断" not in evidence
    assert messages[-1]["content"][0]["text"] == "核对历史"
    assert all(t not in str(messages) for t in ("隔离会话", "未来操作", "失败操作"))
    for i in range(16, 130):
        add(i, str(i) + "长" * 3000)
    end = add(130, "现在")
    db.flush()
    bounded = timeline(db, end)
    assert len(bounded) <= MAX_EVENTS and len("\n".join(bounded)) <= MAX_CHARS
    assert json.loads(bounded[0])[0] == 1 and json.loads(bounded[-1])[0] == 129


def test_plan_recovers_after_two_format_failures(monkeypatch):
    replies = iter(["[]", "{}", '{"topic":"R","jobs":[{"agent":"r","task":"解释"}]}'])
    class Client:
        def chat(self, messages):
            return next(replies)
    monkeypatch.setattr(orchestrator, "get_llm", Client)
    assert orchestrator.ask(orchestrator.Plan, "计划", [])["topic"] == "R"


def test_distant_learning_evidence(client, scene, db):
    headers, _, _ = scene
    cid = client.get("/api/learning/conversation", headers=headers).json()["id"]
    pid = db.get(LearningConversation, cid).project_id
    start = datetime.now(timezone.utc)
    def add(i, text, action="message", status="completed"):
        turn = LearningTurn(project_id=pid, text=text, action=action, status=status,
                            client_id=str(i), created_at=start + timedelta(seconds=i))
        db.add(turn)
        return turn

    add(1, "开始学统计")
    add(2, "以后用英文讲")
    add(3, "请记住，以后改成中文讲")
    add(4, "我把窗口函数的分区和排序搞混了", "feedback")
    add(5, "一条没有共同关键词的原话")
    add(6, "以后用德文讲", status="error")
    for i in range(7, 150):
        add(i, "无关练习" * 400)
    now = add(150, "继续窗口函数，回顾第5轮", status="processing")
    db.flush()
    entries = timeline(db, now)
    seq = [json.loads(e)[0] for e in entries]
    assert {1, 2, 3, 4, 5, 149} <= set(seq)
    assert 6 not in seq and seq == sorted(set(seq))
    assert len("\n".join(entries)) <= MAX_CHARS


def test_routing_recovers_related_problem_and_keeps_required():
    problems = [{"id": str(i), "topic": "均值"} for i in range(40)]
    problems[3].update(topic="窗口函数", covered=["分区"], known=["PostgreSQL"])
    memory = {"problems": problems, "active_problem_id": "1"}
    messages = orchestrator.routing_context(dict(memory=memory, text="继续窗口函数",
        selected={"problem_id": "2"}, messages=[]))
    sent = json.loads(messages[0]["content"].removeprefix("会话记忆："))["problems"]
    assert sent == problems[1:4] + problems[-20:]
    assert len(memory["problems"]) == 40
