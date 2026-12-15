"""教学模式 API 的契约、图片权限和分层答案回归。"""
import base64, copy, json, struct, time, uuid, zlib
import pytest
from sqlalchemy import select
from app.config import settings
from app.agents.llm import StubClient
from app.db import models as m
from app.db.base import SessionLocal
from tests.conftest import auth_header

def png():
    def chunk(k,v):return struct.pack(">I",len(v))+k+v+struct.pack(">I",zlib.crc32(k+v)&0xffffffff)
    return b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",32,16,8,2,0,0,0))+chunk(b"IDAT",zlib.compress((b"\x00"+b"\x80\x90\xff"*32)*16))+chunk(b"IEND",b"")

@pytest.fixture
def setup(client,user_tokens,monkeypatch):
    monkeypatch.setattr(settings,"teaching_mode",False)  # V1.1兼容回归
    h=auth_header(user_tokens["alice@example.com"]);bob=auth_header(user_tokens["bob@example.com"])
    pid=client.post("/api/projects",headers=h,json={"name":"教学回归"}).json()["id"]
    calls=[]
    def chat(self,messages):
        calls.append(copy.deepcopy(messages));action=str(messages[0]["content"])
        out={"mode":"code_tutor","topic":"SQL 行粒度","reply":"先判断要保留订单行还是每组一行。","example":None,"exercise":None,"study_card":None,"summary":None}
        if "当前动作：practice" in action:out["exercise"]={"title":"班级成绩","question":"scores(class,score)，求各班均分。","knowledge":"GROUP BY","hints":["先找出分组变量。","使用 AVG(score)。"],"answer":"SELECT class, AVG(score) FROM scores GROUP BY class;"}
        if "当前动作：example" in action:out["example"]="窗口函数保留明细行。"
        if "当前动作：card" in action:out["mode"]="analysis_coach";out["study_card"]={"question":"学习时间与成绩","unit":"待确认分析单位","variables":"连续成绩，学习时间与基础成绩","cleaning":"区分缺失与零","methods":"考虑线性回归","checks":"残差与共线性","limits":"不能编造p值或因果结论"}
        return json.dumps(out,ensure_ascii=False)
    monkeypatch.setattr(StubClient,"chat",chat)
    return pid,h,bob,calls

def send(c,p,h,text="解释一下",action="message",images=None,**kw):
    return c.post(f"/api/learning/projects/{p}/turns",headers=h,json={"client_id":str(uuid.uuid4()),"text":text,"action":action,"image_ids":images or [],**kw})
def state(c,p,h):
    until=time.monotonic()+15
    while time.monotonic()<until:
        s=c.get(f"/api/learning/projects/{p}/turns",headers=h).json()
        if s["turns"] and s["turns"][-1]["status"]!="processing":return s
        time.sleep(.05)
    raise AssertionError("教学回复超时")
def upload(c,p,h,data=None):return c.post(f"/api/learning/projects/{p}/images",headers=h,files={"file":("q.png",png() if data is None else data,"image/png")})

def test_text_example_no_execution(client,setup):
    p,h,_,calls=setup
    assert send(client,p,h).status_code==202
    assert state(client,p,h)["turns"][-1]["status"]=="completed"
    send(client,p,h,"给个例子","example")
    assert state(client,p,h)["materials"][-1]["kind"]=="example"
    with SessionLocal() as db:
        assert db.scalar(select(m.Execution.id).where(m.Execution.project_id==p)) is None
        assert db.scalar(select(m.AnalysisRun.id).where(m.AnalysisRun.project_id==p)) is None

def test_exercise_hidden_reveal_and_idempotence(client,setup):
    p,h,bob,_=setup;send(client,p,h,"类似题","practice");s=state(client,p,h);a=s["materials"][-1];mid=a["id"]
    assert "SELECT class" not in json.dumps(s) and "先找出分组变量" not in json.dumps(s,ensure_ascii=False)
    assert "private_data" not in json.dumps(s) and "answer" not in a["content"]
    assert client.post(f"/api/learning/materials/{mid}/answer",headers=bob).status_code==404
    hint=client.post(f"/api/learning/materials/{mid}/hint",headers=h).json()
    assert hint["content"]["revealed_hints"]==["先找出分组变量。"] and "answer" not in hint["content"]
    answer=client.post(f"/api/learning/materials/{mid}/answer",headers=h).json()
    assert "SELECT class" in answer["content"]["answer"]
    n=len(state(client,p,h)["turns"]);client.post(f"/api/learning/materials/{mid}/answer",headers=h)
    assert len(state(client,p,h)["turns"])==n

def test_image_only_multiturn_and_permissions(client,setup):
    p,h,bob,calls=setup;response=upload(client,p,h);assert response.status_code==201,response.text
    image=response.json();assert "data" not in image
    assert client.get(image["url"],headers=h).content==png()
    assert client.get(image["url"],headers=bob).status_code==404
    assert client.delete(image["url"],headers=bob).status_code==404
    assert send(client,p,bob,images=[image["id"]]).status_code==404
    assert send(client,p,h,"",images=[image["id"]]).status_code==202
    state(client,p,h)
    assert client.delete(image["url"],headers=h).status_code==409
    send(client,p,h,"继续讲这张图");state(client,p,h)
    blocks=[b for msg in calls[-1] if msg["role"]=="user" and isinstance(msg["content"],list) for b in msg["content"]]
    assert any(b.get("type")=="image_url" and base64.b64encode(png()).decode() in b["image_url"]["url"] for b in blocks)
    assert any(b.get("text")=="继续讲这张图" for b in blocks)
    assert client.get(f"/api/learning/projects/{p}/turns",headers=bob).status_code==404
    assert client.get(f"/api/learning/projects/{p}/archive",headers=bob).status_code==404

def test_upload_validation_and_limits(client,setup,monkeypatch):
    p,h,_,_=setup
    assert upload(client,p,h,b"region,amount\na,1").status_code==400
    assert upload(client,p,h,png()[:-12]).status_code==400
    monkeypatch.setattr(settings,"learning_image_mb",0)
    assert upload(client,p,h).status_code==413
    monkeypatch.setattr(settings,"learning_image_mb",10)
    image=upload(client,p,h).json()
    assert client.delete(image["url"],headers=h).status_code==204
    assert send(client,p,h,"").status_code==400
    assert send(client,p,h,images=["x"]*4).status_code==400

def test_card_edit_and_student_feedback_context(client,setup):
    p,h,bob,calls=setup;send(client,p,h,"梳理分析问题","card");a=state(client,p,h)["materials"][-1]
    body={**a["content"],"unit":"每行一名学生"}
    assert client.patch(f"/api/learning/materials/{a['id']}",headers=bob,json=body).status_code==404
    assert client.patch(f"/api/learning/materials/{a['id']}",headers=h,json=body).json()["content"]["unit"]==body["unit"]
    send(client,p,h,"我的尝试：连续成绩用线性回归","feedback",material_id=a["id"]);state(client,p,h)
    assert body["unit"] in str(calls[-1])

def test_failure_retry_keeps_original_turn(client,setup,monkeypatch):
    p,h,_,_=setup;original=StubClient.chat
    def fail(*a):raise RuntimeError("network failure")
    monkeypatch.setattr(StubClient,"chat",fail)
    turn=send(client,p,h,"原始问题").json();assert state(client,p,h)["turns"][-1]["status"]=="error"
    monkeypatch.setattr(StubClient,"chat",original)
    assert client.post(f"/api/learning/turns/{turn['id']}/retry",headers=h).status_code==202
    s=state(client,p,h);assert len(s["turns"])==1 and s["turns"][0]["text"]=="原始问题" and s["turns"][0]["status"]=="completed"

def test_busy_idempotency_and_legacy_boundary(client,setup,monkeypatch):
    from app.api import learning
    monkeypatch.setattr(learning,"launch",lambda tid:None)
    p,h,_,_=setup;body={"client_id":"same-request","text":"提示一下"};url=f"/api/learning/projects/{p}/turns"
    one=client.post(url,headers=h,json=body);two=client.post(url,headers=h,json=body)
    assert one.status_code==two.status_code==202 and one.json()["id"]==two.json()["id"]
    assert send(client,p,h,"并发问题").status_code==409
    assert client.post(url,headers=h,json={**body,"text":"不同问题"}).status_code==409
    monkeypatch.setattr(settings,"teaching_mode",True)
    for path in (f"/api/projects/{p}/datasets",f"/api/projects/{p}/messages",f"/api/projects/{p}/code/sql","/api/code-versions/x/execute"):
        assert client.post(path,headers=h,json={}).status_code==410

def test_project_delete_cascades_and_json_repair(client,setup,monkeypatch):
    p,h,_,_=setup;original=StubClient.chat;count=[0]
    def malformed_once(self,messages):
        count[0]+=1
        return "not json" if count[0]==1 else original(self,messages)
    monkeypatch.setattr(StubClient,"chat",malformed_once)
    image=upload(client,p,h).json();send(client,p,h,"练习","practice",[image["id"]]);a=state(client,p,h)["materials"][-1]
    assert count[0]==2
    assert client.delete(f"/api/projects/{p}",headers=h).status_code==204
    with SessionLocal() as db:
        assert db.get(m.LearningImage,image["id"]) is None and db.get(m.LearningMaterial,a["id"]) is None
        assert db.scalar(select(m.LearningTurn.id).where(m.LearningTurn.project_id==p)) is None


def test_cross_topic_image_reuse_rejected(client,setup):
    p,h,_,_=setup;other=client.post("/api/projects",headers=h,json={"name":"另一个主题"}).json()["id"]
    image=upload(client,p,h).json()
    assert send(client,other,h,images=[image["id"]]).status_code==404


def test_recent_image_context_is_bounded(client,setup):
    p,h,_,calls=setup
    for i in range(4):
        image=upload(client,p,h).json();send(client,p,h,f"题图{i}",images=[image["id"]]);state(client,p,h)
    images=[b for msg in calls[-1] if isinstance(msg["content"],list) for b in msg["content"] if b.get("type")=="image_url"]
    assert len(images)==3


def test_exercise_answer_leak_rejected(client,setup,monkeypatch):
    p,h,_,_=setup
    answer="SELECT class, AVG(score) AS mean_score FROM scores GROUP BY class;"
    def leak(self,messages):return json.dumps({"mode":"code_tutor","topic":"SQL","reply":answer,"exercise":{"title":"练习","knowledge":"聚合","question":"计算均分","hints":["找分组变量"],"answer":answer}})
    monkeypatch.setattr(StubClient,"chat",leak)
    send(client,p,h,"练习","practice");s=state(client,p,h)
    assert s["turns"][-1]["status"]=="error" and answer not in json.dumps(s)


def test_interrupted_turn_marked_retryable_on_startup(client,setup,monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.api import learning
    p,h,_,_=setup;monkeypatch.setattr(learning,"launch",lambda tid:None)
    t=send(client,p,h,"重启前问题").json()
    monkeypatch.setattr(settings,"teaching_mode",True)
    with TestClient(app) as restarted:
        s=restarted.get(f"/api/learning/projects/{p}/turns",headers=h).json()
    assert s["turns"][0]["id"]==t["id"] and s["turns"][0]["status"]=="error"
    assert "重启" in s["turns"][0]["error"]
