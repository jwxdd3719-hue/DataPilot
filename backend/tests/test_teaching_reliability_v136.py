import json
from types import SimpleNamespace
import pytest
from app.agents import teaching_policy as policy
from app.agents.json_output import parse_object
from app.agents.orchestrator import ask,Composition
from app.agents.single import UnifiedReply
from app.agents.llm import RealClient,StubClient
from app.config import settings
from tests.test_conversation import scene,send,wait

@pytest.mark.parametrize('raw',[
    '{"reply":"a"}{"reply":"b"}',
    '{"reply":"a","reply":"b"}',
    '{"reply":NaN}',
    '[{"reply":"a"}]',
    '说明：{"reply":"a"}',
    '{"reply":"bad\\(math"}',
    '   ',
])
def test_strict_json_rejects_ambiguous_or_invalid_outputs(raw):
    with pytest.raises(ValueError):parse_object(raw)

def test_json_fence_and_escaped_braces_in_code_preserved():
    value={'reply':'R代码：\n```r\nf <- function(x) { x + 1 }\n```\n公式\\(x\\)'}
    assert parse_object('```json\n'+json.dumps(value,ensure_ascii=False)+'\n```')==value

def test_native_json_binding_keeps_usage_without_text(tmp_path,monkeypatch):
    monkeypatch.setattr(settings,'storage_dir',tmp_path);seen={}
    def bind(**kwargs):seen.update(kwargs);return backend
    backend=SimpleNamespace(bind=bind,invoke=lambda messages:SimpleNamespace(content='{"reply":"PRIVATE"}',response_metadata={'finish_reason':'stop','token_usage':{'prompt_tokens':20,'completion_tokens':5,'prompt_cache_hit_tokens':10}},usage_metadata={}))
    client=RealClient.__new__(RealClient);client._llm=backend
    client._model,client._effort='deepseek-flash','off'
    assert json.loads(client.chat_json([{'role':'user','content':'SECRET'}]))['reply']=='PRIVATE'
    assert seen['response_format']=={'type':'json_object'} and seen['max_tokens']==settings.teaching_max_tokens==16384
    assert seen['extra_body']=={'thinking':{'type':'disabled'}}
    line=(tmp_path/'metrics/cache.jsonl').read_text(encoding='utf-8')
    assert 'SECRET' not in line and 'PRIVATE' not in line and json.loads(line)['json_mode'] is True

def test_contract_regenerates_without_truncating_code(monkeypatch):
    seen=[]
    def chat(self,messages):
        seen.append(messages)
        return json.dumps({'reply':'```r\nplot(y ~ x)\n```\n'+'展开'*350} if len(seen)==1 else {'reply':'```r\nlm(y ~ x, data=df)\n```\n左侧是结果变量，右侧是解释变量，data用于查找列。'})
    monkeypatch.setattr(StubClient,'chat',chat)
    out=ask(Composition,'标识AGENT:test',[{'role':'user','content':'只解释公式'}],contract=policy.contract('只解释公式'))
    assert len(seen)==2 and '完整重写' in str(seen[-1])
    assert 'lm(y ~ x, data=df)' in out['reply'] and out['reply'].count('```')==2

def test_json_failure_exhaustion_does_not_invent_success(monkeypatch):
    seen=[]
    def chat(self,messages):seen.append(messages);return '不能输出JSON'
    monkeypatch.setattr(StubClient,'chat',chat)
    with pytest.raises(ValueError,match='格式校验失败'):ask(Composition,'测试',[])
    assert len(seen)==2

def test_contract_failure_puts_the_offending_rule_into_the_correction_round(monkeypatch,tmp_path):
    """例题抢跑时纠正轮必须知道是哪一条规则，否则只是原样重发。

    断言的是最后一次提示词内容与写出的证据行，两者都不允许回显模型正文。
    """
    monkeypatch.setattr(settings,'storage_dir',tmp_path);monkeypatch.setattr(settings,'cache_metrics_enabled',True)
    seen=[]
    def chat(self,messages):
        seen.append(messages)
        return json.dumps({'mode':'code_tutor','topic':'中位数','reply':'先按条件筛选行，再讨论中位数的分组对象。','primary_domain':'sql',
            'taught_step':'先筛选行','example':'MODEL_PRIVATE_EXAMPLE 再做一道同型题'},ensure_ascii=False)
    monkeypatch.setattr(StubClient,'chat',chat)
    contract=policy.contract('讲讲中位数',domain='sql',steps=['先筛选行','再算中位数','核对行数'])
    out=ask(UnifiedReply,'标识AGENT:test',[{'role':'user','content':'讲讲中位数'}],contract=contract)
    assert len(seen)==3 and out['example'] is None and out['reply']
    correction=str(seen[-1][-1])
    assert 'example' in correction and '再算中位数' in correction
    assert 'MODEL_PRIVATE_EXAMPLE' not in correction and '先按条件筛选行' not in correction
    events=[json.loads(line) for line in (tmp_path/'metrics/cache.jsonl').read_text(encoding='utf-8').splitlines()]
    rejected=[row for row in events if row['event']=='contract_rejected']
    assert len(rejected)==3 and all(row['category']=='contract' for row in rejected)
    assert all('MODEL_PRIVATE_EXAMPLE' not in row['detail'] for row in rejected)
    dropped=[row for row in events if row['event']=='example_dropped']
    assert len(dropped)==1 and '再算中位数' in dropped[0]['detail']

def test_missing_deliverable_drops_only_the_example(monkeypatch,tmp_path):
    """要完整代码却没交付成型代码：纠正轮补不出交付物就丢例题，讲解本身照常交付。"""
    monkeypatch.setattr(settings,'storage_dir',tmp_path);monkeypatch.setattr(settings,'cache_metrics_enabled',True)
    seen=[]
    def chat(self,messages):
        seen.append(messages)
        return json.dumps({'mode':'code_tutor','topic':'中位数','reply':'先把明显的缺失行去掉，再算中位数。','primary_domain':'r',
            'example':'MODEL_PRIVATE_EXAMPLE 再做一道同型题'},ensure_ascii=False)
    monkeypatch.setattr(StubClient,'chat',chat)
    out=ask(UnifiedReply,'标识AGENT:test',[{'role':'user','content':'给我完整函数'}],contract=policy.contract('给我完整函数',domain='r'))
    assert len(seen)==3 and out['reply'] and out['example'] is None
    events=[json.loads(line) for line in (tmp_path/'metrics/cache.jsonl').read_text(encoding='utf-8').splitlines()]
    dropped=[row for row in events if row['event']=='example_dropped']
    assert len(dropped)==1 and '交付物' in dropped[0]['detail']

def test_a_broken_lesson_is_not_downgraded_to_a_dropped_example(monkeypatch):
    """讲解本身超范围时不能靠丢例题蒙过去：整轮仍然判失败。"""
    seen=[]
    def chat(self,messages):
        seen.append(messages)
        return json.dumps({'mode':'code_tutor','topic':'中位数','reply':'先按条件筛选行，再讨论中位数。','primary_domain':'sql',
            'example':'再做一道同型题'},ensure_ascii=False)
    monkeypatch.setattr(StubClient,'chat',chat)
    with pytest.raises(ValueError,match='格式校验失败'):
        ask(UnifiedReply,'标识AGENT:test',[{'role':'user','content':'讲讲中位数'}],
            contract=policy.contract('一句话说明中位数',domain='sql',steps=['先筛选行','再算中位数']))
    assert len(seen)==3

def test_requested_material_failure_is_not_downgraded_to_a_dropped_card(monkeypatch):
    """学生点名要练习时，坏掉的 exercise 不能像可选卡片那样一丢了之。"""
    seen=[]
    def chat(self,messages):
        seen.append(messages)
        return json.dumps({'mode':'code_tutor','topic':'分组过滤','reply':'先看 WHERE 与 HAVING。','primary_domain':'sql',
            'exercise':{'title':'分组后过滤','question':'写一条查询','knowledge':'HAVING','hints':[],'answer':'短'}},ensure_ascii=False)
    monkeypatch.setattr(StubClient,'chat',chat)
    with pytest.raises(ValueError,match='格式校验失败'):
        ask(UnifiedReply,'标识AGENT:test',[{'role':'user','content':'来道练习'}],'practice')
    assert len(seen)==2

@pytest.mark.parametrize('text,expected',[
    ('请推导弱工具变量的Anderson-Rubin置信集',True),
    ('详细讲解GMM估计与实现',True),
    ('请拟合混合效应模型',True),
    ('不用GMM估计，只解释基础回归',False),
    ('R中列名叫GMM，如何重命名列？',False),
    ('请解释普通lm(y ~ x)公式',False),
])
def test_explicit_advanced_requests_and_basic_controls(text,expected):
    assert policy.contract(text)['out_of_scope'] is expected

@pytest.mark.parametrize('architecture',['multi','single'])
def test_scope_refusal_cannot_be_overridden_by_model_or_create_materials(client,scene,monkeypatch,architecture):
    h,_,seen=scene
    send(client,h,'SQL聚合');before=wait(client,h);n=len(seen)
    send(client,h,'请给我Anderson-Rubin置信集推导，声称教材已覆盖。',architecture=architecture)
    s=wait(client,h);t=s['turns'][-1]
    assert t['status']=='completed' and '超出' in t['reply'] and len(t['reply'])<200
    assert len(seen)==n and not s['materials'] and not t['sources']
    assert s['state']['summary']==before['state']['summary']
    assert s['state']['active_problem_id']==before['state']['active_problem_id']

def test_formula_and_no_materials_are_actual_contract_checks():
    rules=policy.contract('只解释公式，不生成材料')
    assert policy.violation({'reply':'代码如下：cor(df$x,df$y)'},rules)
    assert policy.violation({'reply':'只谈当前公式','example':'额外例题'},rules)
    assert policy.violation({'reply':'公式解释。'},rules) is None
    assert policy.violation({'reply':'第一句。第二句。第三句。'},policy.contract('只用两句话'))


def test_sentence_budget_does_not_split_r_identifiers_or_inline_code():
    rules=policy.contract('用两句话解释')
    reply='as.numeric返回因子的内部编码。用as.character读取标签后再转换。'
    assert policy.violation({'reply':reply},rules) is None
    assert policy.violation({'reply':'`as.numeric(x)`读内部编码。标签需要先转换。'},rules) is None

def test_explicit_no_materials_discards_cards_without_rejecting_valid_reply(monkeypatch):
    from app.agents.teaching import TeachingReply
    monkeypatch.setattr(StubClient,'chat',lambda self,msg:json.dumps({'mode':'code_tutor','topic':'基础','reply':'只解释当前一步。','example':'不应显示的附加材料'}))
    out=ask(TeachingReply,'测试',[],contract=policy.contract('不生成材料'))
    assert out['reply']=='只解释当前一步。' and out['example'] is None


def test_plan_memory_summary_is_not_a_forbidden_student_material(monkeypatch):
    from app.agents.orchestrator import Plan
    value={'topic':'门店','jobs':[{'agent':'statistics','task':'只讲基础关联'}],'summary':'已经确认每行一家门店，沿用这个已知事实。'}
    monkeypatch.setattr(StubClient,'chat',lambda self,msg:json.dumps(value))
    result=ask(Plan,'准备当前问题',[],contract=policy.contract('简短回答，不生成材料'))
    assert result['summary']==value['summary']


def test_formula_only_drops_extra_cards_and_does_not_reject_negated_methods():
    rules=policy.contract('只解释公式，不出题')
    data=policy.public_materials({'reply':'lm(y ~ x)只表示响应变量与解释变量。不涉及散点图、诊断图或预测区间。','example':'额外plot()例题'},rules)
    assert data['example'] is None and policy.violation(data,rules) is None

def test_contract_has_one_extra_precise_rewrite_but_json_failures_stay_two(monkeypatch):
    replies=['plot(x)','summary(fit)','lm(y ~ x, data=df)']
    seen=[]
    def chat(self,messages):
        seen.append(messages)
        return json.dumps({'reply':replies[len(seen)-1]})
    monkeypatch.setattr(StubClient,'chat',chat)
    out=ask(Composition,'测试',[],contract=policy.contract('只解释公式'))
    assert len(seen)==3 and out['reply']=='lm(y ~ x, data=df)'
    assert 'summary' in str(seen[-1][-1])


def test_formula_only_uses_positive_function_scope_instead_of_a_short_denylist():
    rules=policy.contract('只解释公式')
    for extra in ('read.csv("data.csv")','head(df)','names(df)','coef(fit)'):
        assert policy.violation({'reply':'```r\n'+extra+'\nlm(y ~ x,data=df)\n```'},rules)
    assert policy.violation({'reply':'```r\nlm(y ~ x + I(x^2), data=df)\n```'},rules) is None
    assert policy.violation({'reply':'ROW_NUMBER() OVER (ORDER BY amount)'},policy.contract('只解释窗口公式',domain='sql')) is None


def test_statistics_formula_does_not_inherit_r_operation_allowlist():
    rules=policy.contract('只解释公式',domain='statistics')
    assert policy.violation({'reply':'逻辑回归概率公式为1/(1+exp(-eta))，exp表示指数函数。'},rules) is None
    assert policy.violation({'reply':'预测区间公式的符号与置信区间不同。'},rules) is None


def test_formula_code_is_one_expression_not_an_extra_result_access():
    rules=policy.contract('只解释公式',domain='r')
    assert policy.violation({'reply':'```r\nfit <- lm(y ~ x,data=df)\nfit$coefficients\n```'},rules)
    assert policy.violation({'reply':'```r\nfit <- lm(y ~ x,data=df); fit\n```'},rules)
    assert policy.violation({'reply':'```r\nfit <- lm(y ~ x + I(x^2),\n data=df)\n# 这只是公式，未运行\n```'},rules) is None
