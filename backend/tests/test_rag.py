"""基础RAG的真实数据库检索、领域边界、发布版本、引用与重试快照。"""
import copy,json,uuid
import pytest
from sqlalchemy import select
from app.db.base import SessionLocal
from app.db import models as m
from app.services.knowledge import retrieve,publish,seed_knowledge,builtin_chunks
from app.agents.llm import StubClient
from tests.test_conversation import scene,send,wait

@pytest.mark.parametrize("domain,query,expected",[("sql","COUNT(*) 与 NULL 的计数区别","builtin-sql-null"),("r","is.na na.rm mean 缺失值","builtin-r-na"),("statistics","逻辑回归和线性回归二分类连续","builtin-stats-binary")])
def test_retrieval_returns_relevant_only_allowed_domain(client,domain,query,expected):
    result=retrieve(domain,query)
    assert result["method"]=="lexical" and result["status"]=="hit" and result["documents"][0]["id"]==expected
    assert all(domain in d["domains"] for d in result["documents"]) and len(result["documents"])<=3

def test_empty_or_unrelated_library_has_no_fabricated_sources(client):
    assert retrieve("sql","火星大气层遥感光谱")['status']=="no_match"
    with pytest.raises(ValueError):retrieve("python","code")

def test_seed_idempotent_and_publishing_retires_old_version(client):
    with SessionLocal() as db:
        seed_knowledge(db);seed_knowledge(db)
        assert len(db.scalars(select(m.KnowledgeChunk).where(m.KnowledgeChunk.source_id=="builtin-teaching")).all())==len(builtin_chunks())
        base=copy.deepcopy(builtin_chunks()[0]);source="test-"+uuid.uuid4().hex
        base.update(id=source,source_id=source,title="测试讲义",version="v1")
        publish(db,[base]);db.commit()
        newer={**base,"id":source+"-new","version":"v2"}
        publish(db,[newer]);db.commit()
        assert not db.get(m.KnowledgeChunk,base["id"]).active and db.get(m.KnowledgeChunk,newer["id"]).active
        db.get(m.KnowledgeChunk,newer["id"]).active=False;db.commit()
        assert base["id"] not in [d["id"] for d in retrieve("sql","GROUP BY 窗口 聚合")["documents"]]

def test_import_rejects_private_fields_and_cross_source_collision(client):
    from pydantic import ValidationError
    with SessionLocal() as db:
        row=copy.deepcopy(builtin_chunks()[0]);row.update(source_id="test",private_answer="学生秘密")
        with pytest.raises(ValidationError):publish(db,[row])
        row.pop("private_answer")
        with pytest.raises(ValueError):publish(db,[row])
        with pytest.raises(ValueError):publish(db,builtin_chunks())

def citing(original):
    def chat(self,messages):
        out=json.loads(original(self,messages))
        instruction=messages[0]["content"]
        if "AGENT:sql" in instruction:out["source_ids"]=["builtin-sql-group"]
        elif "AGENT:r" in instruction:out["source_ids"]=["builtin-r-formula"]
        elif "AGENT:statistics" in instruction:out["source_ids"]=["builtin-stats-binary"]
        elif "AGENT:compose" in instruction:out["source_ids"]=["builtin-r-formula","builtin-stats-binary"]
        return json.dumps(out,ensure_ascii=False)
    return chat

def test_specialist_retrieves_and_returns_verified_citation_snapshot(client,scene,monkeypatch):
    h,_,_=scene;monkeypatch.setattr(StubClient,"chat",citing(StubClient.chat))
    send(client,h,"SQL GROUP BY 聚合窗口");s=wait(client,h);t=s["turns"][-1]
    assert t["status"]=="completed" and t["retrieval"][0]["method"]=="lexical"
    assert t["sources"][0]["id"]=="builtin-sql-group" and "GROUP BY" in t["sources"][0]["excerpt"]
    with SessionLocal() as db:
        chunk=db.get(m.KnowledgeChunk,"builtin-sql-group");old=chunk.body;chunk.body="更新后的片段内容，不改变已保存引用";db.commit()
        try:
            current=client.get("/api/learning/conversation",headers=h).json()
            assert current["turns"][-1]["sources"][0]["excerpt"]==t["sources"][0]["excerpt"]
        finally:chunk.body=old;db.commit()

def test_unknown_citation_cannot_be_published(client,scene,monkeypatch):
    h,_,_=scene;original=StubClient.chat
    def fake(self,messages):
        out=json.loads(original(self,messages))
        if "AGENT:sql" in messages[0]["content"]:out["source_ids"]=["unretrieved-textbook-page-99"]
        return json.dumps(out)
    monkeypatch.setattr(StubClient,"chat",fake);send(client,h,"SQL GROUP BY")
    t=wait(client,h)["turns"][-1];assert t["status"]=="error" and t["sources"]==[]

def test_no_match_is_explicit_and_private_exercises_not_indexed(client,scene):
    h,_,_=scene;send(client,h,"火星大气层遥感光谱")
    t=wait(client,h)["turns"][-1]
    assert t["sources"]==[] and t["retrieval"][0]["status"]=="no_match" and "一般知识讲解" in t["reply"]
    send(client,h,"SQL GROUP BY练习","practice");wait(client,h)
    with SessionLocal() as db:
        bodies=" ".join(db.scalars(select(m.KnowledgeChunk.body)).all())
        assert "只应在明确请求后显示的完整参考解法" not in bodies

def test_cross_domain_composition_keeps_only_allowed_child_sources(client,scene,monkeypatch):
    h,_,_=scene;monkeypatch.setattr(StubClient,"chat",citing(StubClient.chat))
    send(client,h,"跨领域：统计二分类逻辑回归连续线性回归与 R lm(公式")
    t=wait(client,h)["turns"][-1];assert t["status"]=="completed"
    assert {s["id"] for s in t["sources"]}=={"builtin-r-formula","builtin-stats-binary"}
    assert [r["domain"] for r in t["retrieval"]]==["statistics","r"]

def test_retry_uses_successful_specialist_retrieval_snapshot(client,scene,monkeypatch):
    from app.services import knowledge
    h,_,_=scene;original=StubClient.chat
    def fail_r(self,messages):
        if "AGENT:r" in messages[0]["content"]:raise RuntimeError("temporary R error")
        return citing(original)(self,messages)
    monkeypatch.setattr(StubClient,"chat",fail_r)
    sent=send(client,h,"跨领域：统计二分类逻辑回归连续线性回归与 R lm(公式").json()
    t=wait(client,h)["turns"][-1];assert t["status"]=="error"
    from app.agents import orchestrator
    actual=orchestrator.retrieve
    def checked(domain,*args,**kwargs):
        assert domain!="statistics","成功节点不应重新检索"
        return actual(domain,*args,**kwargs)
    monkeypatch.setattr(orchestrator,"retrieve",checked)
    monkeypatch.setattr(StubClient,"chat",citing(original))
    client.post(f"/api/learning/turns/{sent['id']}/retry",headers=h)
    t=wait(client,h)["turns"][-1];assert t["status"]=="completed" and t["sources"]
