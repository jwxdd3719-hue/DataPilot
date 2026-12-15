"""按账号从可删除的证据重建画像，跨会话只传递固定词表和统计量。"""
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Literal, get_args

from pydantic import BaseModel
from sqlalchemy import select

from app.db.models import LearningEvidence as Evidence, LearningMaterial
from app.services.forgetting import Recall, TARGET
from app.services.learning_topics import classify

Skill = Literal[
    "SQL 筛选", "SQL 分组聚合", "SQL 表连接", "SQL 子查询", "SQL 窗口函数",
    "SQL 空值", "SQL 排序", "SQL 日期处理", "R 数据类型", "R 索引",
    "R 数据清洗", "R 分组汇总", "R 函数", "R 可视化", "R 模型公式",
    "统计单位", "变量类型", "缺失值处理", "描述统计", "概率分布", "抽样",
    "置信区间", "假设检验", "相关与因果", "线性回归", "逻辑回归", "模型诊断",
]
Cause = Literal[
    "概念混淆", "遗漏条件", "语法错误", "执行顺序错误", "分组粒度错误",
    "连接键错误", "忽略缺失值", "类型或索引错误", "计算错误", "方法选择不当",
    "忽略模型前提", "结果解释错误", "混淆相关与因果",
]


class Assessment(BaseModel):
    skill: Skill
    outcome: Literal["正确", "部分正确", "错误"]
    cause: Cause | None = None


OPTIONS = {"顺序": ["先举例", "先讲原理"], "详略": ["简明", "详细"], "节奏": ["分步讲解", "一次讲完"]}
_PATTERNS = {
    "顺序": (r"先(?:用例子|讲例子|举例|给例子|看例子)", r"先讲(?:原理|概念|理论)"),
    "详略": (r"简洁|简明|简短|精简", r"详细|细致|展开讲"),
    "节奏": (r"一步一步|分步|一步步", r"一次讲完|一次性讲完"),
}
LOCAL = timezone(timedelta(hours=8))
REVIEW_PROMPTS = {
    skill: f"请单独复习「{skill}」，针对这个考点出一道新的练习题，先不要给答案。"
    for skill in get_args(Skill)
}
REVIEW_TARGETS = {prompt: skill for skill, prompt in REVIEW_PROMPTS.items()}


def preferences(text):
    result = {}
    for clause in re.split(r"[。！？!?\n；;]", text):
        if not re.match(r"^\s*(?:请记住|以后|今后|我喜欢|我习惯|我偏好|我更喜欢|每次都)", clause):
            continue
        if re.search(r"这次|本次|这道|假设|比如|例如|如果|不|别|[「“\x22]", clause):
            continue
        for key, patterns in _PATTERNS.items():
            matches = [value for value, pattern in zip(OPTIONS[key], patterns) if re.search(pattern, clause)]
            if len(matches) == 1:
                result[key] = matches[0]
    return result


def record(db, conversation, turn, plan, results):
    if turn.status != "completed" or plan.get("scope") == "out_of_scope":
        return
    prefs = preferences(turn.text or "") if turn.action == "message" else {}
    event = Evidence(user_id=conversation.user_id, turn_id=turn.id,
                     created_at=turn.created_at, preferences=prefs)
    if turn.action == "message" and not prefs and not plan.get("needs_clarification"):
        event.skill = classify(turn.topic, turn.text)
        if event.skill:
            event.outcome = "待验证"
    if (turn.action == "feedback" and turn.material_id and not plan.get("needs_clarification")
            and plan.get("material_id") == turn.material_id):
        exercise = db.get(LearningMaterial, turn.material_id)
        if (exercise and exercise.project_id == conversation.project_id
                and exercise.kind == "exercise" and not exercise.content.get("answer_revealed")):
            evaluations = [r["assessment"] for r in results.values() if r.get("assessment")]
            if len(evaluations) == 1:
                assessment = Assessment.model_validate(evaluations[0])
                event.exercise_id = exercise.id
                event.skill = exercise.private_data.get("review_skill") or assessment.skill
                event.outcome = assessment.outcome
                if event.outcome != "正确":
                    event.cause = assessment.cause
                elif exercise.content.get("revealed_hints"):
                    event.outcome = "提示后答对"
    if prefs or event.skill:
        db.add(event)


def summarize(events, today):
    prefs, progress, seen = {}, {}, set()
    explored = {}
    for event in events:
        prefs.update(event.preferences or {})
        if event.outcome == "待验证":
            explored[event.skill] = event.created_at.astimezone(LOCAL).date()
            continue
        # 每道题仅用第一次可判断的尝试，反复修改同一题不能刷高掌握度。
        if not event.skill or event.exercise_id in seen:
            continue
        seen.add(event.exercise_id)
        day = event.created_at.astimezone(LOCAL).date()
        item = progress.setdefault(event.skill, dict(skill=event.skill, attempts=0, correct=0,
                                                    curve=Recall(), causes=Counter()))
        item["attempts"] += 1
        if event.cause:
            item["causes"][event.cause] += 1
        if event.outcome == "正确":
            item["correct"] += 1
        item["curve"].observe(day, event.outcome)
        item.update(last=day, outcome=event.outcome)
    skills = []
    for item in progress.values():
        estimate = item.pop("curve").estimate(today)
        skills.append({**item, **estimate, "causes": dict(item["causes"].most_common(3))})
    skills.sort(key=lambda entry: (not entry["due_now"], entry["retention"], entry["due"], entry["skill"]))
    untested = [{"skill": skill, "last": day} for skill, day in explored.items() if skill not in progress]
    untested.sort(key=lambda item: item["last"], reverse=True)
    return {"preferences": {k: v for k, v in prefs.items() if v},
            "untested": untested, "target_retention": TARGET,
            "skills": skills, "due_count": sum(s["due_now"] for s in skills)}


def profile(db, user_id, before=None):
    query = select(Evidence).where(Evidence.user_id == user_id)
    if before is not None:
        query = query.where(Evidence.created_at < before)
    rows = db.scalars(query.order_by(Evidence.created_at, Evidence.id))
    return summarize(rows, (before or datetime.now(LOCAL)).astimezone(LOCAL).date())


def context(db, user_id, turn):
    data = profile(db, user_id, turn.created_at)
    if not data["preferences"] and not data["skills"] and not data["untested"]:
        return []
    return [{"role": "system", "content":
             "同账号学习画像，仅作教学参考。当前明确要求优先。按偏好组织讲解，仅对相关知识点"
             "结合错因给针对性提示。untested 只表示涉及过，不能推断掌握度。retention 是按时间估算的记忆保留率，非成绩。不给学生贴标签，不把旧题当作当前事实。"
             "学生询问复习计划时，优先安排到期项；其他任务不插入复习题。不得据此判定本次作答。"
             + json.dumps(data, ensure_ascii=False, default=str)}]
