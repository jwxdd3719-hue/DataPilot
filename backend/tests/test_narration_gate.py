"""先讲后练闸：交付练习或检查点的回复必须已给出讲解；失败只用既有校验预算重试。"""
import json

import pytest

from app.agents import teaching_policy as policy
from app.agents.llm import StubClient
from tests.test_conversation import scene, send, wait
from tests.test_single_v135 import unified

EXERCISE = {"title": "分组练习", "question": "写出每位学生的总消费并筛出前 5 名。", "knowledge": "分组与 HAVING",
            "hints": ["先确定每行代表什么。"], "answer": "完整参考解法：按学生 id 分组，SUM 金额，再用 HAVING 或子查询筛出前五名。"}


@pytest.mark.parametrize("reply", [
    "给你一道练习。",
    "这道题你打算先写哪一步？",
    "请写出你的尝试，写完发给我。",
    "下面是练习题，做完再讨论。",
    "你已理解第一步的判断依据。下面是一个只考这一步的选择题，请先独立作答，不涉及分组或筛选。",
    "你已经掌握了缺失值的处理。这道题只考这一步，做完我们再继续。",
    "```sql\nSELECT student_id, SUM(amount) FROM orders GROUP BY student_id;\n```",
])
def test_prompt_or_code_without_explanation_is_not_narration(reply):
    assert policy.narration_gap(reply)


@pytest.mark.parametrize("reply", [
    "先把每行的粒度想清楚，再按学生分组求和，最后筛出前五名。",
    "HAVING 在聚合之后筛选，所以要先写 GROUP BY 学生编号。",
    "窗口函数按学生分区，`SUM(amount)` 给出每人合计，再在外层筛排名。",
    "这段查询把明细压成每人一行。\n```sql\nSELECT student_id, SUM(amount) FROM orders GROUP BY student_id;\n```",
])
def test_delivered_explanation_passes_gate(reply):
    assert policy.narration_gap(reply) is None


def test_gate_applies_only_when_material_is_shipped():
    rules = policy.contract("出一道练习", action="practice", domain="sql")
    assert policy.violation({"reply": "给你一道 SQL 练习，先自己写。", "topic": "分组", "exercise": EXERCISE}, rules)
    assert policy.violation({"reply": "先理解分组的概念，再做一步尝试。", "topic": "分组", "exercise": EXERCISE}, rules) is None
    assert policy.violation({"reply": "这道题你打算先写哪一步？", "topic": "分组"}, rules) is None


def test_unnarrated_practice_uses_full_correction_budget_and_saves_nothing(client, scene, monkeypatch):
    h, _, seen = scene
    original = StubClient.chat

    def bare(self, messages):
        result = original(self, messages)
        if "AGENT:sql" in messages[0]["content"] and "当前动作：practice" in messages[0]["content"]:
            out = json.loads(result)
            out["reply"] = "给你一道 SQL 练习，先自己写。"
            return json.dumps(out, ensure_ascii=False)
        return result

    monkeypatch.setattr(StubClient, "chat", bare)
    send(client, h, "SQL练习", "practice")
    state = wait(client, h)
    assert state["turns"][-1]["status"] == "error" and state["materials"] == []
    assert len([m for m in seen if "AGENT:sql" in m[0]["content"] and "当前动作：practice" in m[0]["content"]]) == 3


def test_single_architecture_shares_the_same_gate(client, unified, monkeypatch):
    h, _, seen, chat = unified

    def bare(self, messages):
        result = chat(self, messages)
        if "primary_domain" in messages[0]["content"] and "当前动作：practice" in messages[0]["content"]:
            out = json.loads(result)
            out["reply"] = "给你一道 R 练习，先自己写。"
            return json.dumps(out, ensure_ascii=False)
        return result

    monkeypatch.setattr(StubClient, "chat", bare)
    send(client, h, "R练习", "practice", architecture="single")
    state = wait(client, h)
    assert state["turns"][-1]["status"] == "error" and state["materials"] == []
    assert len([m for m in seen if "primary_domain" in m[0]["content"]]) == 3
