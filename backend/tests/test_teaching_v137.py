import json

import pytest

from app.agents import sql_context, teaching_policy
from app.agents.llm import StubClient
from app.services.material_intent import cached_material_action
from tests.test_conversation import scene, send, wait
from tests.test_single_v135 import unified


@pytest.mark.parametrize('text,expected', [
    ('我卡住了，先给一点方向，别直接揭底。','hint'),
    ('再给我一些思路就好','hint'),
    ('给我一个提示，但不要提示','none'),
    ('我写了一个查询，给我一点方向','none'),
    ('另外给我一点方向','none'),
    ('给一点方向，不要新题','none'),
    ('这个方向对吗？','none'),
])
def test_safe_natural_hint(text, expected):
    assert (cached_material_action(text) or 'none')==expected


@pytest.mark.parametrize('architecture',['multi','single'])
def test_natural_hint_updates_same_exercise_once(client, scene, request, architecture):
    h,_,seen=scene
    if architecture=='single':h,_,seen,_=request.getfixturevalue('unified')
    assert send(client,h,'R练习',action='practice',architecture=architecture).status_code==202
    state=wait(client,h)
    material=state['materials'][0]
    before=len(seen)
    body=dict(client_id='soft-hint-test',architecture=architecture,action='feedback',material_id=material['id'],text='我卡住了，先给一点方向，别直接揭底。')
    endpoint='/api/learning/conversation/turns'
    sent=client.post(endpoint,headers=h,json=body)
    assert sent.status_code==202
    state=wait(client,h)
    assert client.post(endpoint,headers=h,json=body).json()['id']==sent.json()['id']
    assert len(seen)==before and state['turns'][-1]['action']=='hint'
    assert len(state['materials'])==1 and state['materials'][0]['id']==material['id']
    assert len(state['materials'][0]['content']['revealed_hints'])==1
    assert not state['materials'][0]['content']['answer_revealed']


@pytest.mark.parametrize('architecture',['multi','single'])
def test_sql_version_persists_with_problem_and_only_changes_on_explicit_switch(client,scene,monkeypatch,architecture):
    h,_,_=scene
    seen=[]

    def chat(self,messages):
        system=messages[0]['content']
        if 'AGENT:master' in system or ('AGENT:single' in system and 'primary_domain' not in system):
            user=str([m['content'] for m in messages if m['role']=='user'][-1])
            return json.dumps(dict(topic='排名',jobs=[dict(agent='sql',task='用窗口函数')],new_problem='独立新题' in user))
        seen.append(messages[1]['content'])
        return json.dumps(dict(primary_domain='sql',topic='排序',mode='code_tutor',reply='用唯一键排序。'),ensure_ascii=False)

    monkeypatch.setattr(StubClient,'chat',chat)
    for text, expected in [('我用MySQL 8.0，解释排名。','8.0'),('如果换成5.7，如何排名？','5.7'),('金额相同怎么稳定排序？','5.7'),('独立新题：SELECT怎么用？',None)]:
        assert send(client,h,text,architecture=architecture).status_code==202
        state=wait(client,h)
        assert state['turns'][-1]['status']=='completed'
        active=next(p for p in state['state']['problems'] if p['id']==state['state']['active_problem_id'])
        assert active.get('sql_environment',{}).get('version')==expected
        if expected:assert f'本题已明确的SQL环境：MySQL {expected}' in seen[-1]
        else:assert '本题已明确的SQL环境' not in seen[-1]


def test_version_validator_discards_incompatible_code_not_explanation():
    context=sql_context.resolve('我们用MySQL5.7.44')
    rules=teaching_policy.contract('只说明兼容性',domain='sql',sql_environment=context)
    assert teaching_policy.violation({'reply':'5.7 不支持 `ROW_NUMBER() OVER` 和 `WITH`。'},rules) is None
    assert teaching_policy.violation({'reply':'```sql\nSELECT ROW_NUMBER() OVER (ORDER BY id) FROM t;\n```'},rules)
    assert teaching_policy.violation({'reply':'```sql\nWITH a AS (SELECT 1) SELECT * FROM a;\n```'},rules)
    assert teaching_policy.violation({'reply':'```sql\nSELECT * FROM t ORDER BY amount DESC, id;\n```'},rules) is None


def test_complete_code_does_not_share_short_explanation_budget():
    rules=teaching_policy.contract('给出完整的 R 函数，并用一两句话说明思路',domain='r')
    reply='保留零行结果。\n```r\n'+('x <- 1\n'*95)+'```'
    assert teaching_policy.violation({'reply':reply},rules) is None
    assert teaching_policy.violation({'reply':'第一句。第二句。第三句。\n'+reply},rules)
