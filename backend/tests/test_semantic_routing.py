"""路由后处理契约；真实语义正确率由独立DeepSeek评测验证，不以关键词stub冒充。"""
import json
from app.agents.llm import StubClient
from tests.test_conversation import scene,send,wait

def test_implicit_topic_change_clears_old_exercise_and_facts(client,scene,monkeypatch):
    h,_,_=scene
    send(client,h,"R练习","practice");before=wait(client,h);old=before["state"]["active_problem_id"]
    original=StubClient.chat
    def route(self,messages):
        out=json.loads(original(self,messages))
        if "AGENT:master" in messages[0]["content"]:out.update(new_problem=True,jobs=[{"agent":"sql","task":"解释连接重复行"}],known=["客户与订单两张表"],unknown=[])
        return json.dumps(out,ensure_ascii=False)
    monkeypatch.setattr(StubClient,"chat",route)
    send(client,h,"我的客户和订单连起来，一个客户出现好几行。")
    s=wait(client,h)
    assert s["state"]["active_problem_id"]!=old and "active_material_id" not in s["state"]
    problem=next(p for p in s["state"]["problems"] if p["id"]==s["state"]["active_problem_id"])
    assert problem["known"]==["客户与订单两张表"]

def test_same_problem_can_switch_specialist_without_switch_word(client,scene):
    h,_,_=scene;send(client,h,"统计回归模型");one=wait(client,h)
    send(client,h,"在R里面要怎么写？");two=wait(client,h)
    assert one["state"]["active_problem_id"]==two["state"]["active_problem_id"]
    assert [c["agent"] for c in two["turns"][-1]["calls"]]==["master","r"]

def test_ambiguous_reference_preserves_confirmed_state(client,scene,monkeypatch):
    h,_,_=scene;send(client,h,"SQL连接问题");one=wait(client,h);original=StubClient.chat
    def uncertain(self,messages):
        out=json.loads(original(self,messages))
        if "AGENT:master" in messages[0]["content"]:out.update(needs_clarification=True,new_problem=True,known=["不应存储的猜测"],summary="不应覆盖原记忆")
        return json.dumps(out,ensure_ascii=False)
    monkeypatch.setattr(StubClient,"chat",uncertain)
    send(client,h,"另外那个呢？");two=wait(client,h)
    assert two["state"]["active_problem_id"]==one["state"]["active_problem_id"] and two["state"]["summary"]==one["state"]["summary"]
    active=next(p for p in two["state"]["problems"] if p["id"]==one["state"]["active_problem_id"])
    assert "不应存储的猜测" not in active["known"]
    task=two["turns"][-1]["calls"][-1]["task"]
    assert "仅问一个" in task and not [m for m in two["materials"] if m["turn_id"]==two["turns"][-1]["id"]]


def test_history_refreshes_state_when_background_finishes_during_poll(client,scene,monkeypatch):
    from app.api import conversation
    from app.db.base import SessionLocal
    from app.db import models as m
    h,_,_=scene;send(client,h,"SQL分组");saved=wait(client,h)
    original=conversation.public_turn
    def finishing(db,t):
        result=original(db,t)
        with SessionLocal() as other:
            c=other.get(m.LearningConversation,saved["id"])
            c.state={**c.state,"poll_state_marker":"background-completed"};other.commit()
        return result
    monkeypatch.setattr(conversation,"public_turn",finishing)
    current=client.get("/api/learning/conversation",headers=h).json()
    assert current["state"]["poll_state_marker"]=="background-completed"
