from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.services.learner_profile import summarize
from app.services.learning_topics import classify


def test_business_skills():
    assert classify("SQL 日期处理", "用 SQL 算次日留存率") == "SQL 留存分析"
    assert classify("DAU 怎么去重", domain="sql") == "SQL 活跃用户去重"
    assert classify("SQL 曝光到点击到支付") == "SQL 转化漏斗"
    assert classify("用 R 做 RFM 用户分层") == "R 用户分层"
    assert classify("tidyr::pivot_longer()") == "R 长宽表转换"
    assert classify("用 R 做留存率折线图 ggplot") == "R 可视化"
    assert classify("A/B 实验怎么估算最小可检测提升？") == "样本量与检验功效"
    assert classify("A/B 测试怎么随机分流") == "A/B 实验设计"
    assert classify("CTR 分母怎么选") == "指标口径"
    assert classify("SQL 留存和复购") is None
    assert classify("怎么提高留存") is None


NOW = datetime(2026, 1, 6, tzinfo=timezone.utc)


def evidence(skill, key=None, result="正确", age=0):
    return SimpleNamespace(skill=skill, exercise_id=key, action="message" if key is None else "feedback",
                           outcome="待验证" if key is None else result, cause=None,
                           created_at=NOW - timedelta(days=age), preferences={})


def domains(events, day=0):
    return summarize(events, NOW.date() + timedelta(days=day))["domains"]


def test_conversations_and_self_rating_do_not_award_mastery():
    events = [evidence("SQL 筛选"), evidence("SQL 筛选"), evidence("SQL 空值"), evidence("描述统计")]
    events[0].preferences = {"数据分析自评": "熟练应用"}
    sql, r, stats = domains(events)
    assert sql["messages"] == 3 and sql["focus"] == "SQL 筛选"
    assert sql["attempts"] == 0 and sql["level"] == stats["level"] == "待验证"
    assert r["level"] == "暂无记录" and stats["messages"] == 1


def test_retries_hints_and_subjects_are_independent():
    sql, r, stats = domains([evidence("R 函数", 1, "错误"), evidence("R 函数", 1),
                             evidence("R 函数", 2, "提示后答对"), evidence("假设检验", 3)])
    assert r["attempts"] == 2 and r["correct"] == 0 and r["hinted"] == 1
    assert r["weak"] == ["R 函数"] and r["level"] == "样本较少"
    assert sql["attempts"] == 0 and stats["correct"] == 1


def test_recent_window_and_review():
    events = [evidence("SQL 筛选", 0, "错误", 5)]
    events += [evidence(["SQL 分组聚合", "SQL 空值"][i % 2], i) for i in range(1, 11)]
    sql = domains(events)[0]
    assert sql["breadth"] == 2 and sql["correct"] == sql["attempts"] == 10
    assert sql["level"] == "基本掌握" and sql["focus"] == "SQL 筛选"
    assert domains(events, 30)[0]["level"] == "待复测"


def test_proficiency_needs_breadth_and_spaced_success():
    skills = ["描述统计", "假设检验", "线性回归"]
    events = [evidence(s, (age, s), age=age) for age in (3, 0) for s in skills]
    assert domains(events)[2]["level"] == "较熟练"
    for e in events:
        e.skill = skills[0]
    assert domains(events)[2]["level"] == "样本较少"
