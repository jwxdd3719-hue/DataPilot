"""真实数据库接口回归；固定LLM用于验证两种编排的契约，不作为教学质量证据。"""
import json
import pytest
from sqlalchemy import select
from app.agents.llm import StubClient
from app.config import settings
from app.db import models as m
from app.db.base import SessionLocal
from tests.test_conversation import scene,send,wait
from tests.test_learning import png

@pytest.fixture
def unified(scene,monkeypatch):
    h,bob,_=scene;seen=[]
    def chat(self,messages):
        seen.append(messages);system=messages[0]['content']
        assert 'AGENT:single' in system
        if 'primary_domain' not in system:
            text=str([msg['content'] for msg in messages if msg['role']=='user'][-1])
            domains=['statistics','r'] if '跨领域' in text else ['r'] if 'R练习' in text else ['statistics'] if '统计单位' in text else ['sql']
            return json.dumps(dict(topic='本轮概念',jobs=[dict(agent=a,task='讲解当前一步') for a in domains],new_problem=False,needs_clarification='指代不清' in text,known=['每行一家门店'],unknown=['单位待确认'],summary='已讨论门店'),ensure_ascii=False)
        domain=next(a for a in ('sql','r','statistics') if 'MODULE:'+a in system)
        out=dict(primary_domain=domain,mode='analysis_coach' if 'MODULE:statistics' in system else 'code_tutor',topic='概念',reply='围绕本轮一步解释，不声称执行。')
        if '当前动作：practice' in system:out['exercise']=dict(title='一步练习',question='请判断缺失值',knowledge='缺失',hints=['第一步先观察向量中的缺失标记。','第二步再考虑逐元素判断的返回值。'],answer='这是私有完整参考解法，只能在明确请求后公开，不能出现在新题的公开内容里。')
        return json.dumps(out,ensure_ascii=False)
    monkeypatch.setattr(StubClient,'chat',chat)
    return h,bob,seen,chat

@pytest.mark.parametrize('text,modules',[('SQL聚合',['sql']),('R练习',['r']),('统计单位',['statistics']),('跨领域：方法与R公式',['statistics','r'])])
def test_unified_module_selection_and_single_identity(client,unified,text,modules):
    h,_,seen,_=unified
    assert send(client,h,text,architecture='single').status_code==202
    state=wait(client,h);t=state['turns'][-1]
    assert t['status']=='completed' and [c['agent'] for c in t['calls']]==['single','single']
    assert len(seen)==2 and [r['domain'] for r in t['retrieval']]==modules
    assert all(('MODULE:'+a in seen[-1][0]['content'])==(a in modules) for a in ('sql','r','statistics'))
    with SessionLocal() as db:assert db.scalar(select(m.Execution.id).where(m.Execution.project_id==db.get(m.LearningTurn,t['id']).project_id)) is None

def test_single_private_material_cache_owner_and_idempotency(client,unified):
    h,bob,seen,_=unified
    body={'client_id':'single-practice','text':'R练习','action':'practice','architecture':'single'}
    t=client.post('/api/learning/conversation/turns',headers=h,json=body).json();state=wait(client,h);a=state['materials'][0]
    assert a['creator_agent']=='r' and '私有完整参考解法' not in json.dumps(state,ensure_ascii=False)
    assert client.post('/api/learning/conversation/turns',headers=h,json=body).json()['id']==t['id']
    assert client.post('/api/learning/conversation/turns',headers=h,json={**body,'architecture':'multi'}).status_code==409
    n=len(seen);send(client,h,'给我一个提示',material_id=a['id'],architecture='single');state=wait(client,h)
    assert len(seen)==n and len(state['materials'][0]['content']['revealed_hints'])==1 and not state['turns'][-1]['calls']
    assert send(client,bob,'给我完整答案',material_id=a['id'],architecture='single').status_code==404

def test_single_retry_pins_engine_and_reuses_prepare(client,unified,monkeypatch):
    h,_,seen,chat=unified
    def fail(self,msg):
        if 'primary_domain' in msg[0]['content']:raise RuntimeError('temporary failure')
        return chat(self,msg)
    monkeypatch.setattr(StubClient,'chat',fail)
    t=send(client,h,'SQL聚合',architecture='single').json();assert wait(client,h)['turns'][-1]['status']=='error'
    monkeypatch.setattr(settings,'agent_architecture','multi');monkeypatch.setattr(StubClient,'chat',chat)
    assert client.post('/api/learning/turns/'+t['id']+'/retry',headers=h).status_code==202
    state=wait(client,h);assert state['turns'][-1]['status']=='completed'
    assert [c['attempts'] for c in state['turns'][-1]['calls']]==[1,2]
    assert len(seen)==2 and len(state['turns'])==1

def test_single_clarification_no_retrieval_or_materials(client,unified,monkeypatch):
    from app.agents import single
    h,_,_,_=unified
    monkeypatch.setattr(single,'retrieve',lambda *a,**k:pytest.fail('clarification must not retrieve'))
    send(client,h,'指代不清',architecture='single');s=wait(client,h)
    assert s['turns'][-1]['status']=='completed' and not s['turns'][-1]['retrieval'] and not s['materials']

def test_single_untrusted_source_rejected_and_image_context_retained(client,unified,monkeypatch):
    h,_,seen,chat=unified
    def invalid(self,msg):
        result=json.loads(chat(self,msg))
        if 'primary_domain' in msg[0]['content']:result['source_ids']=['nonexistent-source']
        return json.dumps(result)
    monkeypatch.setattr(StubClient,'chat',invalid)
    image=client.post('/api/learning/conversation/images',headers=h,files={'file':('q.png',png(),'image/png')}).json()
    send(client,h,'SQL题图',image_ids=[image['id']],architecture='single');s=wait(client,h)
    assert s['turns'][-1]['status']=='error' and not s['materials']
    assert any('image_url' in str(messages) for messages in seen)
    assert len(seen)==3

def test_explicit_multi_override_and_invalid_architecture(client,scene,monkeypatch):
    monkeypatch.setattr(settings,"agent_architecture","single")
    h,_,_=scene;send(client,h,'SQL聚合',architecture="multi");s=wait(client,h)
    assert [c['agent'] for c in s['turns'][-1]['calls']]==['master','sql']
    assert send(client,h,'SQL',architecture='other').status_code==400


def test_config_single_default_is_applied_at_submission(client,unified,monkeypatch):
    h,_,_,_=unified
    from app.config import Settings
    monkeypatch.setattr(settings,'agent_architecture',Settings.model_fields['agent_architecture'].default)
    send(client,h,'SQL聚合');s=wait(client,h)
    assert s['turns'][-1]['status']=='completed'
    assert [c['agent'] for c in s['turns'][-1]['calls']]==['single','single']


def test_ab_aggregation_counts_retry_and_unknown_cost():
    from scripts.eval_architecture_ab import aggregate
    base=dict(architecture='single',turn={'status':'completed'},flags=[],elapsed_seconds=2)
    rows=[dict(base,metrics=[dict(layer='provider',event='completed',parse_attempt=1,input_tokens=100,output_tokens=20,cache_hit_tokens=60,cache_miss_tokens=40),dict(layer='provider',event='error',parse_attempt=2)])]
    report=aggregate(rows)['single']
    assert report['provider_requests']==2 and report['format_retry_calls']==1 and report['provider_errors']==1
    assert report['input_tokens']==100 and report['cache_hit_ratio']==.6
    assert not report['cost_usage_complete'] and report['unknown_or_failed_usage_requests']==1
    assert report['estimated_usd_peak']==2*report['estimated_usd_offpeak']
