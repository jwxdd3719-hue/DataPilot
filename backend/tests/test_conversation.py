"""V1.2 真实接口契约与持久化编排回归；模型输出可控，PG是真实独立测试库。"""
import json,time,uuid,re
import pytest
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy import select
from app.config import settings
from app.agents.llm import StubClient
from app.db import models as m
from app.db.base import SessionLocal
from tests.test_learning import png

@pytest.fixture
def scene(client,monkeypatch):
    monkeypatch.setattr(settings,"teaching_mode",True)
    monkeypatch.setattr(settings,"agent_architecture","multi")  # 本文件验证多Agent编排。
    h={"Authorization":"Bearer "+client.post("/api/auth/register",json={"email":f"v12-{uuid.uuid4()}@example.com","password":"password123"}).json()["token"]}
    bob={"Authorization":"Bearer "+client.post("/api/auth/register",json={"email":f"v12-{uuid.uuid4()}@example.com","password":"password123"}).json()["token"]}
    seen=[]
    def chat(self,messages):
        instruction=messages[0]["content"];seen.append(messages)
        user=[msg["content"] for msg in messages if msg["role"]=="user"]
        text=str(user[-1]) if user else ""
        if "AGENT:master" in instruction:
            agent="r" if re.search(r"(?<![A-Za-z])R(?![A-Za-z])",text) else "statistics" if "统计" in text or "回归" in text else "sql"
            jobs=[{"agent":a,"task":"讲解"+a} for a in (["statistics","r"] if "跨领域" in text else [agent])]
            return json.dumps({"topic":agent+"教学","jobs":jobs,"new_problem":"换题" in text,"known":["每行一名学生"],"unknown":["缺失机制待确认"],"summary":"已经讨论统计单位，每行一名学生；避免重复询问。"},ensure_ascii=False)
        if "AGENT:compose" in instruction:return json.dumps({"reply":"先判断统计模型，再理解R公式。"})
        agent=next(a for a in ("sql","r","statistics") if "AGENT:"+a in instruction)
        out={"mode":"analysis_coach" if agent=="statistics" else "code_tutor","topic":agent,"reply":"先理解"+agent+"的概念，再做一步尝试。"}
        if "当前动作：practice" in instruction:out["exercise"]={"title":agent+"练习","question":"请说出分组变量，并写出思路。","knowledge":agent,"hints":["先确定每行代表什么，再确定分组变量。","然后选择适合的聚合函数与目标列。"],"answer":"这是一段只应在明确请求后显示的完整参考解法，包含分组、聚合与检查步骤。"}
        if "当前动作：example" in instruction:out["example"]="AI生成的"+agent+"学习示例。"
        if "当前动作：summary" in instruction:out["summary"]="先明确单位，再选择方法。"
        if "当前动作：card" in instruction:out["study_card"]={k:"已知每行一名学生，其他待确认" for k in ("question","unit","variables","cleaning","methods","checks","limits")}
        return json.dumps(out,ensure_ascii=False)
    monkeypatch.setattr(StubClient,"chat",chat)
    client.post("/api/learning/conversation",headers=h)
    return h,bob,seen

def send(c,h,text="SQL 分组",action="message",**extra):
    return c.post("/api/learning/conversation/turns",headers=h,json={"client_id":str(uuid.uuid4()),"text":text,"action":action,**extra})
def wait(c,h):
    until=time.monotonic()+12
    while time.monotonic()<until:
        s=c.get("/api/learning/conversation",headers=h).json()
        if s["turns"] and s["turns"][-1]["status"]!="processing":return s
        time.sleep(.03)
    raise AssertionError("主对话超时")
def roles(s):return [c["agent"] for c in s["turns"][-1]["calls"]]

def test_unique_bootstrap_across_tabs(client,scene):
    h,bob,_=scene
    with ThreadPoolExecutor(max_workers=3) as pool:
        ids=list(pool.map(lambda _:client.post("/api/learning/conversation",headers=h).json()["id"],range(3)))
    assert len(set(ids))==1
    assert client.post("/api/learning/conversation",headers=bob).json()["id"]!=ids[0]
    assert client.get("/api/projects",headers=h).json()["items"]==[]

@pytest.mark.parametrize("text,agent",[("SQL 聚合","sql"),("R mutate 报错","r"),("统计回归变量","statistics")])
def test_three_real_nodes(client,scene,text,agent):
    h,_,_=scene;assert send(client,h,text).status_code==202
    s=wait(client,h);assert s["turns"][-1]["status"]=="completed" and roles(s)==["master",agent]
    assert all(c["attempts"]==1 and c["status"]=="completed" for c in s["turns"][-1]["calls"])
    with SessionLocal() as db:
        t=db.get(m.LearningTurn,s["turns"][-1]["id"])
        assert db.scalar(select(m.Execution.id).where(m.Execution.project_id==t.project_id)) is None

def test_cross_domain_order_and_private_composition(client,scene):
    h,_,seen=scene;send(client,h,"跨领域：统计模型加 R 公式")
    s=wait(client,h);assert roles(s)==["master","statistics","r","master"]
    r=next(msg for msg in seen if "AGENT:r" in msg[0]["content"])
    assert "前序子Agent的公开讲解" in str(r) and "statistics的概念" in str(r)
    assert "result" not in json.dumps(s["turns"][-1]["calls"])

def test_retry_only_failed_child(client,scene,monkeypatch):
    h,_,_=scene;original=StubClient.chat
    def failing(self,messages):
        if "AGENT:r" in messages[0]["content"]:raise RuntimeError("temporary R failure")
        return original(self,messages)
    monkeypatch.setattr(StubClient,"chat",failing)
    turn=send(client,h,"跨领域：统计和 R").json();s=wait(client,h)
    assert s["turns"][-1]["status"]=="error" and roles(s)==["master","statistics","r"]
    monkeypatch.setattr(StubClient,"chat",original)
    assert client.post(f"/api/learning/turns/{turn['id']}/retry",headers=h).status_code==202
    s=wait(client,h);calls=s["turns"][-1]["calls"]
    assert len(s["turns"])==1 and s["turns"][-1]["status"]=="completed"
    assert [(c["agent"],c["attempts"]) for c in calls]==[("master",1),("statistics",1),("r",2),("master",1)]

def test_inline_practice_private_cache_and_owner_feedback(client,scene):
    h,bob,seen=scene;send(client,h,"R 练习","practice");s=wait(client,h);a=s["materials"][0]
    assert a["creator_agent"]=="r" and a["problem_id"] and a["turn_id"]==s["turns"][0]["id"]
    assert "完整参考解法" not in json.dumps(s,ensure_ascii=False) and "private_data" not in json.dumps(s)
    before=len(seen);send(client,h,"再提示一步",material_id=a["id"]);s=wait(client,h)
    assert len(seen)==before and len(s["materials"][0]["content"]["revealed_hints"])==1
    send(client,h,"换题：SQL 聚合");wait(client,h)
    send(client,h,"我的尝试：用平均值","feedback",material_id=a["id"]);s=wait(client,h)
    assert roles(s)==["master","r"]
    assert client.post(f"/api/learning/materials/{a['id']}/answer",headers=bob).status_code==404
    answer=client.post(f"/api/learning/materials/{a['id']}/answer",headers=h).json()
    assert "完整参考解法" in answer["content"]["answer"]

def test_new_problem_clears_old_exercise_cache(client,scene):
    h,_,seen=scene;send(client,h,"SQL 练习","practice");one=wait(client,h)
    send(client,h,"换题：统计回归");two=wait(client,h)
    assert two["state"]["active_problem_id"]!=one["state"]["active_problem_id"]
    assert "active_material_id" not in two["state"]
    n=len(seen);send(client,h,"再提示一步");wait(client,h);assert len(seen)>n

def test_images_and_pagination_ownership(client,scene):
    h,bob,seen=scene
    image=client.post("/api/learning/conversation/images",headers=h,files={"file":("question.png",png(),"image/png")}).json()
    assert client.get(image["url"],headers=bob).status_code==404
    assert send(client,bob,"",image_ids=[image["id"]]).status_code==404
    send(client,h,"",image_ids=[image["id"]]);one=wait(client,h)
    assert any(b.get("type")=="image_url" for msg in seen[-1] if isinstance(msg["content"],list) for b in msg["content"])
    for i in range(3):send(client,h,f"继续{i}");wait(client,h)
    page=client.get("/api/learning/conversation?limit=2",headers=h).json()
    older=client.get("/api/learning/conversation?limit=2&before="+page["next_cursor"],headers=h).json()
    assert len(page["turns"])==len(older["turns"])==2 and older["next_cursor"] is None
    assert not set(t["id"] for t in page["turns"])&set(t["id"] for t in older["turns"])
    assert client.get("/api/learning/conversation?before="+one["turns"][0]["id"],headers=bob).status_code==404

def test_idempotency_and_busy_guard(client,scene,monkeypatch):
    from app.api import learning
    h,_,_=scene;monkeypatch.setattr(learning,"launch",lambda _:None)
    body={"client_id":"same","text":"SQL"};url="/api/learning/conversation/turns"
    a=client.post(url,headers=h,json=body);b=client.post(url,headers=h,json=body)
    assert a.status_code==b.status_code==202 and a.json()["id"]==b.json()["id"]
    assert client.post(url,headers=h,json={**body,"text":"R"}).status_code==409
    assert send(client,h,"另一个问题").status_code==409
    # 本用例不启动线程，清理状态，以免影响下一个 TestClient 启动恢复检查。
    with SessionLocal() as db:t=db.get(m.LearningTurn,a.json()["id"]);t.status="error";db.commit()

def test_archives_preserved_and_writes_closed(client,scene):
    h,bob,_=scene
    user=client.get("/api/auth/me",headers=h).json()
    with SessionLocal() as db:
        p=m.Project(user_id=user["id"],name="历史教学");db.add(p);db.flush()
        t=m.LearningTurn(project_id=p.id,client_id="old",text="旧问题",reply="旧讲解",status="completed");db.add(t);db.flush()
        a=m.LearningMaterial(project_id=p.id,turn_id=t.id,kind="study_card",title="旧卡",content={"unit":"旧单位"});db.add(a);db.flush();pid,tid,mid=p.id,t.id,a.id;db.commit()
    archive=client.get(f"/api/learning/archives/{pid}",headers=h)
    assert archive.json()["turns"][0]["text"]=="旧问题" and archive.json()["materials"][0]["content"]["unit"]=="旧单位"
    assert client.get(f"/api/learning/archives/{pid}",headers=bob).status_code==404
    for path,method,body in [("/api/projects","POST",{"name":"新主题"}),(f"/api/projects/{pid}","DELETE",None),(f"/api/projects/{pid}","PATCH",{"name":"改名"}),(f"/api/learning/projects/{pid}/turns","POST",{"text":"x","client_id":"new"}),(f"/api/learning/turns/{tid}/retry","POST",None)]:
        assert client.request(method,path,headers=h,json=body).status_code==410
    fields=("question","unit","variables","cleaning","methods","checks","limits")
    assert client.patch(f"/api/learning/materials/{mid}",headers=h,json={k:"变更" for k in fields}).status_code==410
    assert client.get(f"/api/learning/archives/{pid}",headers=h).json()["turns"][0]["reply"]=="旧讲解"

def test_summary_memory_and_card_edit(client,scene):
    h,_,seen=scene;send(client,h,"统计回归","card");s=wait(client,h);a=s["materials"][0]
    body={**a["content"],"unit":"每行一名学生，不重复询问"}
    assert client.patch(f"/api/learning/materials/{a['id']}",headers=h,json=body).status_code==200
    send(client,h,"继续解释","feedback",material_id=a["id"]);wait(client,h)
    assert body["unit"] in str(seen[-1])
    master=[messages for messages in seen if "AGENT:master" in messages[0]["content"]][-1]
    assert "已经讨论统计单位" in str(master)

@pytest.mark.parametrize("leak_field",["reply","knowledge"])
def test_invalid_route_and_answer_leak_not_completed(client,scene,monkeypatch,leak_field):
    h,_,_=scene;original=StubClient.chat
    def bad(self,messages):
        if "AGENT:master" in messages[0]["content"]:return json.dumps({"topic":"bad","jobs":[{"agent":"python","task":"run"}]})
        return original(self,messages)
    monkeypatch.setattr(StubClient,"chat",bad);send(client,h);s=wait(client,h)
    assert s["turns"][-1]["status"]=="error" and roles(s)==["master"]
    monkeypatch.setattr(StubClient,"chat",original)
    tid=s["turns"][-1]["id"];client.post(f"/api/learning/turns/{tid}/retry",headers=h);wait(client,h)
    def leak(self,messages):
        result=original(self,messages)
        if "当前动作：practice" in messages[0]["content"] and "AGENT:sql" in messages[0]["content"]:
            data=json.loads(result)
            if leak_field=="reply":data["reply"]=data["exercise"]["answer"]
            else:data["exercise"]["knowledge"]=data["exercise"]["answer"]
            return json.dumps(data)
        return result
    monkeypatch.setattr(StubClient,"chat",leak);send(client,h,"SQL练习","practice");s=wait(client,h)
    assert s["turns"][-1]["status"]=="error" and "完整参考解法" not in json.dumps(s,ensure_ascii=False)


def test_private_answer_must_be_complete_not_placeholder(client,scene,monkeypatch):
    h,_,_=scene;original=StubClient.chat
    def placeholder(self,messages):
        result=original(self,messages)
        if "AGENT:sql" in messages[0]["content"] and "当前动作：practice" in messages[0]["content"]:
            out=json.loads(result);out["exercise"]["answer"]="（参考答案暂不公开，待你提交自己的尝试后再逐项核对。）";return json.dumps(out)
        return result
    monkeypatch.setattr(StubClient,"chat",placeholder)
    send(client,h,"SQL练习","practice");s=wait(client,h)
    assert s["turns"][-1]["status"]=="error" and s["materials"]==[]

def test_return_to_old_problem_restores_its_image(client,scene,monkeypatch):
    h,_,seen=scene
    image=client.post("/api/learning/conversation/images",headers=h,files={"file":("old.png",png(),"image/png")}).json()
    send(client,h,"SQL题图",image_ids=[image["id"]]);s=wait(client,h);old=s["state"]["active_problem_id"]
    # 模拟题图已超出最近12轮；保留原轮次和附件，最新上下文不直接带图。
    from datetime import datetime,timedelta,timezone
    with SessionLocal() as db:
        conversation=db.scalar(select(m.LearningConversation).where(m.LearningConversation.id==s["id"]))
        for i in range(13):db.add(m.LearningTurn(project_id=conversation.project_id,client_id=str(uuid.uuid4()),text="其他讨论",reply="已讨论",status="completed",created_at=datetime.fromisoformat(s["turns"][0]["created_at"])+timedelta(microseconds=i+1)))
        db.commit()
    original=StubClient.chat
    def back(self,messages):
        result=original(self,messages)
        if "AGENT:master" in messages[0]["content"]:
            plan=json.loads(result);plan.update(problem_id=old,new_problem=False);return json.dumps(plan)
        return result
    monkeypatch.setattr(StubClient,"chat",back)
    send(client,h,"回到最早的 SQL 题图");s=wait(client,h)
    assert s["state"]["active_problem_id"]==old
    blocks=[b for msg in seen[-1] if isinstance(msg["content"],list) for b in msg["content"] if b.get("type")=="image_url"]
    assert len(blocks)==1


def test_new_exercise_becomes_active_and_cached_send_is_idempotent(client,scene):
    h,_,seen=scene
    send(client,h,"SQL练习","practice");one=wait(client,h);first=one["materials"][-1]
    send(client,h,"再出一道 SQL 练习","practice");two=wait(client,h);second=two["materials"][-1]
    assert first["id"]!=second["id"] and two["state"]["active_material_id"]==second["id"]
    before=len(seen);body={"text":"再提示一步","client_id":"cached-request"}
    a=client.post("/api/learning/conversation/turns",headers=h,json=body);wait(client,h)
    b=client.post("/api/learning/conversation/turns",headers=h,json=body);s=wait(client,h)
    assert a.json()["id"]==b.json()["id"] and len(seen)==before
    assert [len(m["content"]["revealed_hints"]) for m in s["materials"]]==[0,1]
    client.post(f"/api/learning/materials/{first['id']}/hint",headers=h)
    assert client.get("/api/learning/conversation",headers=h).json()["state"]["active_material_id"]==first["id"]


def test_retry_old_failure_keeps_later_conversation_summary(client,scene,monkeypatch):
    h,_,_=scene;original=StubClient.chat
    def fail_r(self,messages):
        if "AGENT:r" in messages[0]["content"]:raise RuntimeError("temporary error")
        return original(self,messages)
    monkeypatch.setattr(StubClient,"chat",fail_r)
    failed=send(client,h,"跨领域：统计与 R").json();assert wait(client,h)["turns"][-1]["status"]=="error"
    def later(self,messages):
        result=original(self,messages)
        if "AGENT:master" in messages[0]["content"]:
            p=json.loads(result);p["summary"]="后来确认：SQL使用PostgreSQL方言，用户已掌握窗口函数。";return json.dumps(p)
        return result
    monkeypatch.setattr(StubClient,"chat",later)
    send(client,h,"换题：SQL 窗口函数");s=wait(client,h);assert "PostgreSQL" in s["state"]["summary"]
    active = s["state"]["active_problem_id"]
    monkeypatch.setattr(StubClient,"chat",original)
    client.post(f"/api/learning/turns/{failed['id']}/retry",headers=h)
    for _ in range(200):
        s=client.get("/api/learning/conversation",headers=h).json()
        t=next(t for t in s["turns"] if t["id"]==failed["id"])
        if t["status"]!="processing":break
        time.sleep(.03)
    assert t["status"]=="completed" and "PostgreSQL" in s["state"]["summary"]
    assert "每行一名学生" in s["state"]["summary"]
    assert s["state"]["active_problem_id"] == active


@pytest.mark.parametrize("text,cache_action",[("再提示一步","hint"),("给我完整答案","answer")])
def test_selected_exercise_text_requests_use_cache_not_feedback_model(client,scene,text,cache_action):
    h,_,seen=scene;send(client,h,"R练习","practice");s=wait(client,h);a=s["materials"][0]
    count=len(seen);body={"client_id":"selected-cache","text":text,"action":"feedback","material_id":a["id"]}
    first=client.post("/api/learning/conversation/turns",headers=h,json=body);s=wait(client,h)
    again=client.post("/api/learning/conversation/turns",headers=h,json=body)
    assert first.status_code==again.status_code==202 and first.json()["id"]==again.json()["id"]
    assert len(seen)==count and s["turns"][-1]["action"]==cache_action and not s["turns"][-1]["calls"]
    if cache_action=="answer":assert s["materials"][0]["content"]["answer_revealed"]
    else:assert len(s["materials"][0]["content"]["revealed_hints"])==1 and "answer" not in s["materials"][0]["content"]

def test_exhausted_hint_explains_next_step_without_repeating_or_revealing(client,scene):
    h,_,seen=scene;send(client,h,"SQL练习","practice");s=wait(client,h);a=s["materials"][0]
    for _ in range(2):client.post(f"/api/learning/materials/{a['id']}/hint",headers=h)
    n=len(seen);send(client,h,"再提示一步",material_id=a["id"]);s=wait(client,h)
    assert len(seen)==n and "提示已经看完" in s["turns"][-1]["reply"]
    assert "完整参考解法" not in s["turns"][-1]["reply"] and "answer" not in s["materials"][0]["content"]
    assert len(s["materials"][0]["content"]["revealed_hints"])==2

@pytest.mark.parametrize("domain,text,expected",[("r","R dplyr group 聚合筛选","r-filter"),("statistics","SQL group 回归变量","regression"),("sql","R filter GROUP BY","sql-group")])
def test_examples_match_specialist_domain(domain,text,expected):
    from app.agents.teaching_examples import select_example
    assert select_example(text,domain=domain)["id"]==expected
    assert select_example("JOIN",domain="statistics") is None

def test_composition_gets_original_question_and_confirmed_facts(client,scene):
    h,_,seen=scene;text="跨领域：统计模型和 R，只解释公式，不要完整课程；每行一名学生"
    send(client,h,text);s=wait(client,h);assert s["turns"][-1]["status"]=="completed"
    messages=next(msg for msg in seen if "AGENT:compose" in msg[0]["content"])
    payload=json.loads(messages[-1]["content"])
    assert payload["question"]==text and payload["known"]==["每行一名学生"]
    assert list(payload["specialists"])==["statistics","r"]
    assert "private_reference" not in str(payload) and "exercise" not in str(payload)
