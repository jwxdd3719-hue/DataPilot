"""按账号从可删除的证据重建画像，跨会话只传递固定词表和统计量。"""
import json
import re
from collections import Counter, deque
from datetime import datetime, timedelta, timezone
from typing import Literal, get_args

from pydantic import BaseModel
from sqlalchemy import select

from app.db.models import LearningEvidence as Evidence, LearningMaterial, LearningTurn
from app.services.forgetting import Recall, TARGET
from app.services.learning_topics import classify
from app.services.business_skills import SCENARIOS

Skill = Literal[
    "SQL 筛选", "SQL 分组聚合", "SQL 表连接", "SQL 子查询", "SQL 窗口函数",
    "SQL 空值", "SQL 排序", "SQL 日期处理", "R 数据类型", "R 索引",
    "R 数据清洗", "R 分组汇总", "R 函数", "R 可视化", "R 模型公式",
    "统计单位", "变量类型", "缺失值处理", "描述统计", "概率分布", "抽样",
    "置信区间", "假设检验", "相关与因果", "线性回归", "逻辑回归", "模型诊断",
    "SQL 活跃用户去重", "SQL 留存分析", "SQL 转化漏斗", "SQL 复购分析",
    "R 数据关联", "R 长宽表转换", "R 用户分层", "R 指标异动拆解",
    "指标口径", "A/B 实验设计", "样本量与检验功效", "分群与辛普森悖论",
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


OPTIONS = {"数据分析自评": ["刚开始学习", "基本掌握", "熟练应用", "深入研究"],
           "顺序": ["先举例", "先讲原理"], "详略": ["简明", "详细"], "节奏": ["分步讲解", "一次讲完"]}
_PATTERNS = {
    "顺序": (r"先(?:用例子|讲例子|举例|给例子|看例子)", r"先讲(?:原理|概念|理论)"),
    "详略": (r"简洁|简明|简短|精简", r"详细|细致|展开讲"),
    "节奏": (r"一步一步|分步|一步步", r"一次讲完|一次性讲完"),
}
LOCAL = timezone(timedelta(hours=8))
REVIEW_PROMPTS = {
    skill: f"请单独复习「{skill}」，以互联网产品分析为背景出一道新题。"
           f"任务是{SCENARIOS[skill]}。给出必要的模拟数据或条件，先不要给答案。"
    for skill in get_args(Skill)
}
REVIEW_TARGETS = {prompt: skill for skill, prompt in REVIEW_PROMPTS.items()}
REVIEW_TARGETS.update({
    f"请单独复习「{skill}」，针对这个考点出一道新的练习题，先不要给答案。": skill
    for skill in get_args(Skill)
})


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
    diagnosis = next((r["_diagnosis"] for r in results.values() if r.get("_diagnosis")), None)
    if turn.action == "message" and not prefs and not plan.get("needs_clarification"):
        jobs = plan.get("jobs") or []
        domain = jobs[0].get("agent") if len(jobs) == 1 else None
        event.skill = classify(turn.topic, turn.text, domain=domain)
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
                    if not event.cause and diagnosis and diagnosis["skill"] == event.skill:
                        event.cause = diagnosis.get("cause")
                elif exercise.content.get("revealed_hints"):
                    event.outcome = "提示后答对"
    # 诊断题没有正式练习 ID，不影响独立正确率和复习曲线。
    if diagnosis and not event.exercise_id and turn.action == "message":
        event.skill = diagnosis["skill"]
        event.outcome = "诊断：" + diagnosis["finding"]
        event.cause = diagnosis.get("cause")
    if prefs or event.skill:
        db.add(event)


DOMAINS = ("SQL", "R", "应用统计")


def domain_of(skill):
    if skill.startswith("SQL "):
        return "SQL"
    if skill.startswith("R "):
        return "R"
    return "应用统计"


def domain_summary(name, discussions, recent, skills, untested):
    tested = [s for s in skills if domain_of(s["skill"]) == name]
    pending = [s["skill"] for s in untested if domain_of(s["skill"]) == name]
    # 只比较最近十道不同题的首次有效作答。话题热度只用于选题。
    n = len(recent)
    correct = sum(outcome == "正确" for _, outcome in recent)
    recent_skills = {skill for skill, _ in recent}
    breadth = len(recent_skills)
    due = [s["skill"] for s in tested if s["due_now"]]
    weak = [s["skill"] for s in tested if s["level"] == "需巩固"]
    stable = [s["skill"] for s in tested if s["level"] in ("逐渐熟练", "较稳定")]
    if not n:
        level = "待验证" if pending or discussions else "暂无记录"
    elif n < 3 or breadth < 2:
        level = "样本较少"
    elif correct / n < 0.6:
        level = "需巩固"
    elif all(s["due_now"] for s in tested if s["skill"] in recent_skills):
        level = "待复测"
    elif n >= 6 and breadth >= 3 and correct / n >= 0.8 and len(recent_skills.intersection(stable)) >= 2:
        level = "较熟练"
    elif correct / n >= 0.8:
        level = "基本掌握"
    else:
        level = "初步掌握"
    popular = [k for k, _ in discussions.most_common()]
    targets = due + weak + [k for k in popular if k in pending] + pending
    return dict(name=name, level=level, messages=sum(discussions.values()),
                topics=popular[:3], attempts=n, correct=correct, breadth=breadth,
                hinted=sum(outcome == "提示后答对" for _, outcome in recent),
                stable=stable[:2], weak=weak[:2], due=len(due),
                focus=targets[0] if targets else None)


def summarize(events, today):
    prefs, progress, seen = {}, {}, set()
    diagnostics = {}
    explored = {}
    discussions = {name: Counter() for name in DOMAINS}
    recent = {name: deque(maxlen=10) for name in DOMAINS}
    for event in events:
        prefs.update(event.preferences or {})
        if (event.outcome or "").startswith("诊断："):
            diagnostics[event.skill] = dict(skill=event.skill, finding=event.outcome[3:], cause=event.cause)
            explored[event.skill] = event.created_at.astimezone(LOCAL).date()
            continue
        if event.outcome == "待验证":
            if getattr(event, "action", None) == "message":
                discussions[domain_of(event.skill)][event.skill] += 1
            explored[event.skill] = event.created_at.astimezone(LOCAL).date()
            continue
        # 每道题仅用第一次可判断的尝试，反复修改同一题不能刷高掌握度。
        if not event.skill or event.exercise_id in seen:
            continue
        seen.add(event.exercise_id)
        diagnostics.pop(event.skill, None)
        recent[domain_of(event.skill)].append((event.skill, event.outcome))
        day = event.created_at.astimezone(LOCAL).date()
        item = progress.setdefault(event.skill, dict(skill=event.skill, attempts=0, correct=0,
                                                    curve=Recall(), causes=Counter()))
        item["attempts"] += 1
        item["error_streak"] = (item.get("error_streak", 0) + 1
                                if event.outcome in ("错误", "部分正确") else 0)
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
            "domains": [domain_summary(d, discussions[d], recent[d], skills, untested) for d in DOMAINS],
            "untested": untested, "target_retention": TARGET,
            "skills": skills, "diagnostics": list(diagnostics.values()),
            "due_count": sum(s["due_now"] for s in skills)}


def profile(db, user_id, before=None):
    query = (select(Evidence.skill, Evidence.preferences, Evidence.created_at, Evidence.exercise_id,
                    Evidence.outcome, Evidence.cause, LearningTurn.action)
             .outerjoin(LearningTurn, Evidence.turn_id == LearningTurn.id)
             .where(Evidence.user_id == user_id))
    if before is not None:
        query = query.where(Evidence.created_at < before)
    rows = db.execute(query.order_by(Evidence.created_at, Evidence.id))
    return summarize(rows, (before or datetime.now(LOCAL)).astimezone(LOCAL).date())


def context(db, user_id, turn, *, data=None):
    if data is None:
        data = profile(db, user_id, turn.created_at)
    if not data["preferences"] and not data["skills"] and not data["untested"]:
        return []
    return [{"role": "system", "content":
             "同账号学习画像，仅作教学参考。当前明确要求优先。优先按 domains 对应方向的作答表现调整难度，样本较少时只参考具体考点。对话次数与自评都不代表实际掌握。按偏好组织讲解，仅对相关知识点"
             "结合错因给针对性提示。untested 只表示涉及过，不能推断掌握度。retention 是按时间估算的记忆保留率，非成绩。不给学生贴标签，不把旧题当作当前事实。"
             "学生询问复习计划时，优先安排到期项；其他任务不插入复习题。不得据此判定本次作答。"
             + json.dumps(data, ensure_ascii=False, default=str)}]
