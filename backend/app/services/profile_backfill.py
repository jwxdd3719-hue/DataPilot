"""一次性本地补录。只读历史会话，写入受控标签和迁移标记。"""
from collections import Counter
from typing import get_args

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import (
    LearningAgentCall as Call, LearningConversation as Conversation,
    LearningEvidence as Evidence, LearningMaterial as Material,
    LearningTurn as Turn, ProfileMigration,
)
from app.services.learner_profile import Assessment, Cause, preferences
from app.services.learning_topics import classify, verdict

VERSION = "history-v1"


def _assessment(values):
    valid = []
    for data in values:
        try:
            valid.append(Assessment.model_validate(data))
        except ValidationError:
            continue
    return valid[0] if len(valid) == 1 else None


def _cause(description):
    if not isinstance(description, str):
        return None
    matches = [c for c in get_args(Cause) if c in description[:100]]
    return matches[0] if len(matches) == 1 else None


def backfill(db):
    # PostgreSQL 唯一键串行化并发启动。调用者将标记和所有证据在同一个事务提交。
    claimed = db.scalar(insert(ProfileMigration).values(version=VERSION)
                        .on_conflict_do_nothing().returning(ProfileMigration.version))
    if not claimed:
        return {"already_applied": True}
    stats, users = Counter(), set()

    def save(user_id, **values):
        users.add(user_id)
        db.add(Evidence(user_id=user_id, **values))
        stats[values.get("outcome") or "偏好"] += 1
        if sum(stats.values()) % 500 == 0:
            db.flush()

    owner = Conversation.user_id
    active = Conversation.deleted_at.is_(None)
    eligible = (select(Turn.id).join(Conversation, Conversation.project_id == Turn.project_id)
                .where(active, Turn.status == "completed", Turn.action == "feedback"))
    labels = {}
    for tid, data in db.execute(select(Call.turn_id, Call.result["assessment"]).where(
            Call.turn_id.in_(eligible), Call.status == "completed", Call.result.has_key("assessment"))):
        if data:
            labels.setdefault(tid, []).append(data)

    # 用揭示轮次的时间区分先答后看和先看后答。无时间记录时保守使用材料标记。
    reveals = {}
    for pid, mid, action, at in db.execute(select(
            Turn.project_id, Turn.material_id, Turn.action, Turn.created_at).where(
                Turn.status == "completed", Turn.action.in_(["hint", "answer"]),
                Turn.material_id.is_not(None)).order_by(Turn.created_at)):
        reveals.setdefault((pid, mid, action), at)

    rows = (select(owner, Turn.id, Turn.project_id, Turn.created_at, Turn.action, Turn.text,
                   Turn.topic, Turn.reply, Material.id.label("mid"), Material.kind,
                   Material.content["knowledge"].astext.label("knowledge"),
                   Material.content["question"].astext.label("question"),
                   Material.private_data["creator_agent"].astext.label("domain"),
                   Material.content["answer_revealed"].astext.label("answered"),
                   Material.content["revealed_hints"].label("hints"))
            .select_from(Turn).join(Conversation, Conversation.project_id == Turn.project_id)
            .outerjoin(Material, (Material.project_id == Turn.project_id) &
                       (Material.id == Turn.material_id))
            .where(active, Turn.status == "completed", Turn.action.in_(["message", "feedback"]),
                   ~select(Evidence.id).where(Evidence.turn_id == Turn.id).exists())
            .order_by(Turn.created_at, Turn.id))

    for row in db.execute(rows.execution_options(yield_per=256)):
        base = dict(turn_id=row.id, created_at=row.created_at)
        if row.action == "message":
            prefs = preferences(row.text or "")
            if prefs:
                save(row.user_id, **base, preferences=prefs)
                continue
            skill = classify(row.topic, row.text)
            if skill:
                save(row.user_id, **base, skill=skill, outcome="待验证")
            continue
        if row.kind != "exercise":
            continue
        assessment = _assessment(labels.get(row.id, []))
        skill = assessment.skill if assessment else classify(row.knowledge, row.question, row.topic, domain=row.domain)
        if not skill:
            continue
        answer_at = reveals.get((row.project_id, row.mid, "answer"))
        hint_at = reveals.get((row.project_id, row.mid, "hint"))
        answered = answer_at <= row.created_at if answer_at else row.answered == "true"
        hinted = hint_at <= row.created_at if hint_at else bool(row.hints)
        outcome = assessment.outcome if assessment else verdict(row.reply)
        cause = assessment.cause if assessment else None
        if not outcome or answered:
            save(row.user_id, **base, skill=skill, outcome="待验证")
            continue
        if outcome == "正确":
            cause = None
            if hinted:
                outcome = "提示后答对"
        elif not cause:
            cause = _cause(row.reply)
        save(row.user_id, **base, skill=skill, outcome=outcome, exercise_id=row.mid, cause=cause)

    # 老检查卡没有独立提交轮次。使用首次实际选择和卡片创建日，跳过无尝试的卡片。
    checks = (select(owner, Material.id, Material.created_at, Material.content, Turn.topic,
                     Material.private_data["creator_agent"].astext, Material.private_data["misreads"])
              .select_from(Material).join(Conversation, Conversation.project_id == Material.project_id)
              .join(Turn, (Turn.id == Material.turn_id) & (Turn.project_id == Material.project_id))
              .where(active, Material.kind == "check", Turn.status == "completed",
                     ~select(Evidence.id).where(Evidence.exercise_id == Material.id).exists()))
    for uid, mid, at, content, topic, domain, misreads in db.execute(checks.execution_options(yield_per=256)):
        attempts = content.get("attempts") or []
        if not isinstance(attempts, list) or not attempts or not isinstance(attempts[0], dict):
            continue
        correct = attempts[0].get("correct")
        skill = classify(content.get("step"), content.get("question"), topic, domain=domain)
        if skill and isinstance(correct, bool):
            choice = attempts[0].get("choice")
            cause = None
            if not correct and isinstance(misreads, list) and type(choice) is int and 0 <= choice < len(misreads):
                cause = _cause(misreads[choice])
            save(uid, exercise_id=mid, created_at=at, skill=skill,
                 outcome="正确" if correct else "错误", cause=cause)
    db.flush()
    return {"accounts": len(users), **stats}
