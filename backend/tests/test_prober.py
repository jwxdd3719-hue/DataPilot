"""真实对话接口、独立 PostgreSQL 与可控的模型响应。"""
import json

import pytest

from app.agents.llm import StubClient
from app.agents.prober import profile_evidence, route
from tests.test_conversation import scene, send, wait
from tests.test_single_v135 import unified


@pytest.fixture
def tutor(client, unified, monkeypatch):
    h, bob, _, original = unified
    requests = []

    def respond(self, messages):
        system = messages[0]["content"]
        if "AGENT:prober" in system:
            request = json.loads(messages[-1]["content"])
            requests.append(request)
            if "超时" in request["answer"]:
                raise TimeoutError()
            if "格式异常" in request["answer"]:
                return '{"skill":"unknown"}'
            wrong = "只能匹配一次" in request["answer"]
            return json.dumps(dict(skill="SQL 表连接", finding="存在缺口" if wrong else "待确认",
                cause="概念混淆", evidence="只考虑左表行数", strategy="逐行匹配",
                question="左表每行能匹配右表几行？"))
        data = json.loads(original(self, messages))
        if "primary_domain" not in system:
            data["topic"] = "SQL 表连接"
            text = str([m for m in messages if m["role"] == "user"][-1])
            if "诊断" in text:
                data["diagnosis"] = "deep_probe"
            data["new_problem"] = "换题" in text
        else:
            if "连接不会增加行数" in str(messages):
                data.update(reply="连接可能增加行数。", correction=dict(skill="SQL 表连接",
                    cause="概念混淆", claim="连接不会增加行数", explanation="连接可能增加行数"))
            if "当前动作：feedback" in system:
                data["assessment"] = dict(skill="SQL 表连接", outcome="错误", cause="概念混淆")
            for message in messages:
                content = message["content"]
                if isinstance(content, str) and content.startswith("内部诊断数据"):
                    advice = json.loads(content.split("：", 1)[1])
                    if advice.get("question"):
                        data.update(asked_probe=True, reply="我们先看一行，它能匹配几行？")
                    elif advice.get("strategy"):
                        data.update(reply="我们来" + advice["strategy"] + "。")
        return json.dumps(data)

    monkeypatch.setattr(StubClient, "chat", respond)

    def turn(text, action="message", **kw):
        assert send(client, h, text, action, architecture="single", **kw).status_code == 202
        state = wait(client, h)
        assert state["turns"][-1]["status"] == "completed"
        return state

    return turn, requests, h, bob


def test_probe_followup_profile_and_account_boundary(client, tutor):
    turn, requests, h, bob = tutor
    first = turn("请诊断 SQL JOIN 行数问题")
    assert [c["agent"] for c in first["turns"][-1]["calls"]] == ["single", "prober", "single"]
    assert first["state"]["pending_probe"]["count"] == 1
    assert requests[0]["original"] is None
    second = turn("只能匹配一次")
    assert requests[-1]["previous_question"] == first["turns"][-1]["reply"]
    assert requests[-1]["original"] == "请诊断 SQL JOIN 行数问题"
    assert "逐行匹配" in second["turns"][-1]["reply"]
    assert "pending_probe" not in second["state"]
    profile = client.get("/api/learning/profile", headers=h).json()
    assert profile["skills"] == []
    assert profile["diagnostics"] == [dict(skill="SQL 表连接", finding="存在缺口", cause="概念混淆")]
    assert not client.get("/api/learning/profile", headers=bob).json()["diagnostics"]
    turn("还是没懂")
    assert requests[-1]["history"] == profile["diagnostics"]


def test_correction_without_probe_is_not_a_graded_attempt(client, tutor):
    turn, requests, h, _ = tutor
    turn("连接不会增加行数")
    data = client.get("/api/learning/profile", headers=h).json()
    assert not requests and not data["skills"]
    assert data["diagnostics"] == [dict(skill="SQL 表连接", finding="存在缺口", cause="概念混淆")]


def test_correction_requires_two_quotes_and_respects_diagnosis():
    s = dict(action="message", text="分组不会减少行数", plan={})
    note = dict(skill="SQL 分组聚合", cause="概念混淆", claim=s["text"], explanation="每组输出一行")
    result = dict(reply="每组输出一行。", correction=note)
    assert profile_evidence(s, dict(result, asked_probe=True), {})["source"] == "teacher"
    assert profile_evidence(s, dict(result, asked_probe=True), {"question":"请举例"}) is None
    assert profile_evidence(s, result, {"skill": note["skill"], "finding": "待确认"})["source"] == "teacher"
    assert profile_evidence(s, result, {"finding": "理解正确"})["finding"] == "理解正确"
    assert profile_evidence(s, dict(result, reply="继续讲解"), {}) is None
    assert profile_evidence(dict(s, text="什么是分组"), result, {}) is None
    assert profile_evidence(dict(s, text="跳过诊断，分组不会减少行数"), result, {}) is None


@pytest.mark.parametrize("text", [
    "我认为只要相关就代表因果，这样理解对吗？",
    "两个样本量相等，所以必须配对，这样合理吗？",
])
def test_claim_guard_is_not_topic_specific(text):
    s = dict(action="message", text=text, plan=dict(problem_id="x", topic="统计",
             jobs=[dict(agent="statistics")]), memory={})
    request = route(s)
    assert request["reason"] == "claim_check"
    assert request["original"] is None and request["answer"] == text
    assert not route(dict(s, text="跳过诊断。" + text))
    assert not route(dict(s, text="我觉得统计比较难，请举个例子。"))


def test_limit_and_skip(tutor):
    turn, requests, *_ = tutor
    turn("诊断 JOIN")
    turn("猜的")
    turn("不确定")
    final = turn("还是说不清")
    assert [x["remaining"] for x in requests] == [3, 2, 1, 0]
    assert "pending_probe" not in final["state"]
    turn("诊断 JOIN")
    assert "pending_probe" not in turn("跳过，直接讲解")["state"]
    turn("诊断 JOIN")
    assert "pending_probe" not in turn("换题，讲讲 SQL 排序")["state"]
    assert len(requests) == 6


@pytest.mark.parametrize("text", ["诊断超时", "诊断格式异常"])
def test_optional_tool_failure(tutor, text):
    turn, requests, *_ = tutor
    state = turn(text)
    assert len(requests) == 1 and "pending_probe" not in state["state"]
    assert "围绕本轮" in state["turns"][-1]["reply"]


def test_private_solution_is_never_forwarded(tutor):
    turn, requests, *_ = tutor
    exercise = turn("SQL 练习", "practice")["materials"][-1]
    turn("诊断一下我的作答", "feedback", material_id=exercise["id"])
    assert requests[0]["original"] == exercise["content"]["question"]
    assert "私有完整参考解法" not in json.dumps(requests, ensure_ascii=False)


def test_profile_only_then_escalation_on_two_distinct_errors(client, tutor):
    turn, requests, h, _ = tutor
    for i in range(3):
        exercise = turn("SQL 练习", "practice")["materials"][-1]
        turn("我认为只有一行", "feedback", material_id=exercise["id"])
        assert len(requests) == int(i == 2)
        profile = client.get("/api/learning/profile", headers=h).json()
        assert profile["skills"][0]["attempts"] == i + 1
    assert requests[0]["history"][0]["error_streak"] == 2


def test_repeated_error_trigger_is_skill_specific():
    s = dict(plan=dict(jobs=[dict(agent="sql")], topic="SQL 表连接", problem_id="p",
                       material_id="m", diagnosis="profile_update"),
             selected=dict(id="m", content={}), text="我的答案", action="feedback", memory={},
             probe_history=[dict(skill="SQL 分组聚合", causes={"概念混淆": 2}, outcome="错误", error_streak=2)])
    assert route(s) is None
    s["probe_history"][0]["skill"] = "SQL 表连接"
    assert route(s)["history"] == s["probe_history"]
    s["selected"]["content"]["answer_revealed"] = True
    assert route(s) is None
