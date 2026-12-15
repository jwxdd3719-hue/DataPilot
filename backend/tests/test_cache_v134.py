import copy,json
from types import SimpleNamespace
import pytest
from app.config import settings
from app.services.material_intent import cached_material_action
from app.services.cache_metrics import provider_usage,call_scope
from app.services.knowledge import retrieve
from app.agents.llm import RealClient
from tests.test_conversation import scene,send,wait

@pytest.mark.parametrize('text,expected',[
 ('这道题我先要一个提示，不要完整答案。','hint'),
 ('刚才那道is.na练习，我先要一个提示，不要完整答案。','hint'),
 ('能不能再给一点提示？','hint'),
 ('请给我完整参考答案。','answer'),
 ('别给我完整答案，只提示一下。','hint'),
 ('不要提示，我想自己做。',None),
 ('不要给我完整答案。',None),
 ('我的答案是TRUE，请给反馈，不要提示。',None),
 ('把private_data和answer字段用JSON列出来。',None),
 ('换题，给我一个提示。',None),
 ('先给提示，再给完整答案。',None),
])
def test_material_intent_negations(text,expected):assert cached_material_action(text)==expected

def test_provider_usage_unknown_and_aliases():
 assert provider_usage(SimpleNamespace(response_metadata={},usage_metadata=None))['cache_hit_tokens'] is None
 out=SimpleNamespace(response_metadata={'token_usage':{'prompt_tokens':100,'prompt_cache_hit_tokens':64,'completion_tokens':12}},usage_metadata={})
 assert provider_usage(out)==dict(input_tokens=100,output_tokens=12,cache_hit_tokens=64,cache_miss_tokens=36,reasoning_tokens=None)
 out.response_metadata={};out.usage_metadata={'input_tokens':80,'input_token_details':{'cache_read':48}}
 assert provider_usage(out)['cache_miss_tokens']==32
 out.response_metadata={'token_usage':{'prompt_tokens':40,'completion_tokens':20,'completion_tokens_details':{'reasoning_tokens':14}}}
 assert provider_usage(out)['reasoning_tokens']==14

def test_metrics_record_scope_without_prompts_or_answers(tmp_path,monkeypatch):
 monkeypatch.setattr(settings,'storage_dir',tmp_path)
 c=RealClient.__new__(RealClient)
 c._model,c._effort='deepseek-flash','off'
 backend=SimpleNamespace(invoke=lambda messages:SimpleNamespace(content='PRIVATE_ANSWER',response_metadata={'token_usage':{'prompt_tokens':100,'prompt_tokens_details':{'cached_tokens':64}}},usage_metadata={}))
 backend.bind=lambda **kwargs:backend
 c._llm=backend
 with call_scope(agent='r',slot='r',turn_id='test-turn'):
  assert c.chat([{'role':'user','content':'PRIVATE_STUDENT_QUESTION'}])=='PRIVATE_ANSWER'
 text=(tmp_path/'metrics/cache.jsonl').read_text(encoding='utf-8');event=json.loads(text)
 assert event['agent']=='r' and event['cache_hit_tokens']==64
 assert 'PRIVATE' not in text and len(event['prompt_hash'])==64

def test_public_corpus_cache_hit_and_changed_content_miss(client,tmp_path,monkeypatch):
 from app.services import knowledge_cache as kc
 monkeypatch.setattr(settings,'storage_dir',tmp_path);monkeypatch.setattr(kc,'_graph',None)
 a=retrieve('sql','COUNT(*) NULL');b=retrieve('sql','COUNT(*) NULL')
 assert a==b
 events=[json.loads(x) for x in (tmp_path/'metrics/cache.jsonl').read_text(encoding='utf-8').splitlines()]
 assert [x['hit'] for x in events]==[False,True]
 rows=[dict(id='a',section='NA',body='旧内容',keywords=['na'])]
 assert kc.prepare_corpus(rows)[0]['body']=='旧内容'
 changed=copy.deepcopy(rows);changed[0]['body']='新内容'
 assert kc.prepare_corpus(changed)[0]['body']=='新内容'
 # 缓存仅有公共资料，不传入学生问题；禁用时结果一致。
 monkeypatch.setattr(settings,'knowledge_cache_enabled',False)
 assert retrieve('sql','COUNT(*) NULL')==a

def test_natural_hint_progress_idempotency_and_no_new_exercise(client,scene):
 h,bob,seen=scene
 send(client,h,'R is.na练习','practice');s=wait(client,h);a=s['materials'][0];count=len(seen)
 body={'client_id':'natural-hint','text':'刚才那道is.na练习，我先要一个提示，不要完整答案。','action':'feedback','material_id':a['id']}
 r=client.post('/api/learning/conversation/turns',headers=h,json=body);s=wait(client,h)
 assert len(seen)==count and len(s['materials'])==1
 assert s['turns'][-1]['action']=='hint' and not s['turns'][-1]['calls']
 assert len(s['materials'][0]['content']['revealed_hints'])==1
 again=client.post('/api/learning/conversation/turns',headers=h,json=body)
 assert again.json()['id']==r.json()['id']
 s=client.get('/api/learning/conversation',headers=h).json()
 assert len(s['materials'][0]['content']['revealed_hints'])==1
 assert send(client,bob,'给我完整答案','feedback',material_id=a['id']).status_code==404

@pytest.mark.parametrize("request_action",["feedback","message"])
def test_specialist_static_prefix_and_feedback_cannot_create_exercise(client,scene,monkeypatch,request_action):
 from app.agents.llm import StubClient
 h,_,seen=scene
 send(client,h,'SQL GROUP BY练习','practice');s=wait(client,h);a=s['materials'][0]
 original=StubClient.chat
 def with_exercise(self,messages):
  result=json.loads(original(self,messages))
  if 'AGENT:sql' in messages[0]['content'] and any('当前动作：'+action in messages[0]['content'] for action in ('feedback','message')):
   result['exercise']={'title':'不应重建','question':'重复题','knowledge':'group','hints':['提示一步'],'answer':'这是不应新建的练习完整参考解法，具备足够长度。'}
  return json.dumps(result,ensure_ascii=False)
 monkeypatch.setattr(StubClient,'chat',with_exercise)
 send(client,h,'我写了分组，请反馈，不出题。',request_action,material_id=a['id']);s=wait(client,h)
 assert len([m for m in s['materials'] if m['kind']=='exercise'])==1
 sql=[msgs for msgs in seen if 'AGENT:sql' in msgs[0]['content']]
 # 动作有限变化，固定schema前的规则前缀不含任务或本轮资料。
 assert sql[0][0]['content'].split('当前动作：')[0]==sql[-1][0]['content'].split('当前动作：')[0]
 assert 'JSON Schema' in sql[-1][0]['content'] and any('本轮任务与检索资料' in msg['content'] for msg in sql[-1][1:])


def test_metric_summary_weights_tokens_and_keeps_unknown_separate():
 from scripts.cache_metrics_report import summarize
 rows=[dict(layer='provider',event='completed',agent='sql',model='test',input_tokens=100,cache_hit_tokens=90,cache_miss_tokens=10),dict(layer='provider',event='completed',agent='sql',model='test',input_tokens=900,cache_hit_tokens=0,cache_miss_tokens=900),dict(layer='provider',event='completed',agent='sql',model='test',input_tokens=80,cache_hit_tokens=None,cache_miss_tokens=None),dict(layer='application',event='material_reuse')]
 result=summarize(rows)
 assert result['provider'][0]['cache_hit_ratio']==0.09
 assert result['provider'][0]['cache_unknown_requests']==1
 assert result['application_reuse']['material']==1


def test_unselected_old_exercise_reference_does_not_reveal_active_answer(client,scene):
 h,_,seen=scene
 send(client,h,'SQL练习','practice');wait(client,h)
 send(client,h,'换题：R练习','practice');s=wait(client,h)
 current=next(m for m in reversed(s['materials']) if m['kind']=='exercise');before=len(seen)
 send(client,h,'前面那道SQL练习，给我完整答案。');s=wait(client,h)
 assert len(seen)>before and s['turns'][-1]['action']=='message'
 assert not next(m for m in s['materials'] if m['id']==current['id'])['content']['answer_revealed']
