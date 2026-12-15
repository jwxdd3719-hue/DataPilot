import pytest

from app.agents.r_few_shot import select_examples
from app.config import settings
from tests.test_conversation import scene, send, wait
from tests.test_single_v135 import unified


def selected(text, **overrides):
    options=dict(enabled=True, modules=['r'], action='message', clarification=False, formula_only=False)
    options.update(overrides)
    return tuple(e.id for e in select_examples(text, **options))


@pytest.mark.parametrize('text,ids',[
    ('R，交付完整函数。只返回有完整七天窗口的日期，非缺失数值求总额。',('trailing-window',)),
    ('R 编程题。按组返回有效个数，NA要过滤，无有效记录的组还得保留，空输入返回零行。',('keep-empty-group','empty-filter')),
    ('给出完整 R 函数。没有订单的合计0，有订单但金额全缺失保留NA。',('missing-total',)),
    ('R 编程题。筛选有效行，空表有正确列名。',('empty-filter',)),
    ('x == NA 为什么不行？',()),
])
def test_selects_task_shape(text,ids):
    assert selected(text)==ids


@pytest.mark.parametrize('options',[dict(enabled=False),dict(modules=['sql']),dict(action='feedback'),
                                   dict(action='practice'),dict(clarification=True),dict(formula_only=True)])
def test_excludes_unrelated_or_sensitive_turns(options):
    assert selected('R 编程题，空表，求完整七天窗口',**options)==()


def test_switch_changes_only_dynamic_teaching_messages(client,unified,monkeypatch):
    h,_,seen,_=unified
    text='R练习题：给出完整 R 函数，筛选记录后空表也保留列。不生成材料。'
    for enabled in (False,True):
        monkeypatch.setattr(settings,'teaching_r_few_shot_enabled',enabled)
        assert send(client,h,text,architecture='single').status_code==202
        state=wait(client,h)
        assert state['turns'][-1]['status']=='completed' and not state['materials']
    assert len(seen)==4
    first_plan,first_teach,second_plan,second_teach=seen
    label='独立R教学示范'
    assert all(label not in str(messages) for messages in (first_plan,first_teach,second_plan))
    assert label in str(second_teach)
    assert first_teach[0]==second_teach[0]
