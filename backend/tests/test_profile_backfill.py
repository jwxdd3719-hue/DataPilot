from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import delete, select

from app.db import models as m
from app.services import profile_backfill
from app.services.forgetting import Recall, TARGET
from app.services.learner_profile import profile
from app.services.learning_topics import verdict
from tests.test_conversation import scene


def test_curve_depends_on_retrieval_history():
    start = date(2026, 1, 1)
    end = start + timedelta(days=10)
    short, long, lapsed = Recall(), Recall(), Recall()
    short.observe(end - timedelta(days=1), "正确")
    long.observe(start, "正确")
    lapsed.observe(start, "错误")
    assert lapsed.retention(start) < TARGET
    assert lapsed.estimate(start)["due"] == start + timedelta(days=1)
    for curve in (short, long, lapsed):
        curve.observe(end, "正确")
        due = curve.estimate(end)["due"]
        assert curve.retention(due) <= TARGET + 1e-10
        assert curve.retention(due - timedelta(days=1)) > TARGET
        assert 0 <= curve.retention(end + timedelta(days=10000)) < 0.1
    assert long.half_life > short.half_life > lapsed.half_life
    assert long.estimate(end)["due"] > short.estimate(end)["due"]
    for days in range(1, 100):
        long.observe(end + timedelta(days=days * 365), "正确")
    assert long.half_life < 800


def test_dont_grade_ambiguous_teacher_feedback():
    assert verdict("你的答案完全正确。") == "正确"
    assert verdict("答案不正确。") == "错误"
    assert verdict("你的答案不完全正确。") == "部分正确"
    for response in ("方向是对的，但有一处遗漏", "正确写法如下", "没错吗？", "代码在这里"):
        assert verdict(response) is None


def test_import_is_scoped_and_reset_survives_restart(client, scene, db, monkeypatch):
    monkeypatch.setattr(profile_backfill, "VERSION", "test-" + str(uuid4()))
    headers, other, _ = scene
    def convo(h):
        cid = client.post("/api/learning/conversation", headers=h).json()["id"]
        return db.get(m.LearningConversation, cid)
    c, outsider = convo(headers), convo(other)
    now = datetime.now(timezone.utc) - timedelta(days=30)

    def turn(i, action, text="", mid=None, reply="", status="completed", owner=c):
        t = m.LearningTurn(project_id=owner.project_id, client_id=str(i), action=action,
                           material_id=mid, text=text, reply=reply, status=status,
                           created_at=now + timedelta(minutes=i))
        db.add(t)
        db.flush()
        return t

    def material(i, kind, **content):
        parent = turn(i, "practice")
        material = m.LearningMaterial(project_id=c.project_id, turn_id=parent.id, kind=kind,
                                      title="旧题", content=content, created_at=parent.created_at)
        db.add(material)
        db.flush()
        return material.id
    turn(0, "message", "以后先举例。")
    turn(1, "message", "以后先讲原理", status="error")
    turn(2, "message", "SQL 窗口函数")
    mid = material(3, "exercise", knowledge="SQL 分组聚合", answer_revealed=True)
    turn(4, "feedback", "SELECT ...", mid, "你的答案完全正确。")
    turn(5, "answer", mid=mid)
    turn(6, "feedback", "照抄", mid, "正确。")
    turn(7, "feedback", "不属于这道题", mid, "正确。", owner=outsider)
    mid = material(8, "exercise", knowledge="SQL 表连接")
    turn(9, "hint", mid=mid)
    turn(10, "feedback", "JOIN", mid, "答对了！")
    check = material(11, "check", step="假设检验", attempts=[{"choice": 1, "correct": False}, {"correct": True}])
    db.get(m.LearningMaterial, check).private_data = {"misreads": ["", "概念混淆"]}
    material(12, "check", step="描述统计", attempts=[])
    mid = material(13, "exercise", knowledge="缺失值处理")
    feedback = turn(14, "feedback", "is.na()", mid)
    db.add(m.LearningAgentCall(turn_id=feedback.id, agent="r", slot="r", task="点评",
           status="completed", result={"assessment": {"skill":"缺失值处理","outcome":"错误","cause":"语法错误"}}))
    c.archived_at = now + timedelta(days=3)
    db.flush()
    profile_backfill.backfill(db)
    data = profile(db, c.user_id)
    assert data["preferences"] == {"顺序": "先举例"}
    assert [s["skill"] for s in data["untested"]] == ["SQL 窗口函数"]
    items = {s["skill"]: s for s in data["skills"]}
    assert len(items) == 4
    assert items["SQL 分组聚合"]["correct"] == 1
    assert items["SQL 表连接"]["outcome"] == "提示后答对"
    assert items["假设检验"]["outcome"] == "错误"
    assert items["假设检验"]["causes"] == {"概念混淆": 1}
    assert items["缺失值处理"]["causes"] == {"语法错误": 1}
    assert profile(db, outsider.user_id)["skills"] == []
    db.execute(delete(m.LearningEvidence).where(m.LearningEvidence.user_id == c.user_id))
    assert profile_backfill.backfill(db) == {"already_applied": True}
    assert not db.scalar(select(m.LearningEvidence.id).where(m.LearningEvidence.user_id == c.user_id))
