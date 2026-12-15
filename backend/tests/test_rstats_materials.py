"""R/统计教材发布、中文召回、授权溯源、跨专业组合与私有材料边界。"""
import json
from pathlib import Path
import pytest
from sqlalchemy import select,update
from app.db.base import SessionLocal
from app.db.models import KnowledgeChunk
from app.services.knowledge import ChunkIn,publish,retrieve
from app.agents.llm import StubClient
from tests.test_conversation import scene,send,wait

KNOWLEDGE=Path(__file__).resolve().parents[1]/'knowledge'
PACKAGES=['r_foundations','statistics_foundations']
SOURCES={'carpentries-r-novice','datapilot-r4-notes','openintro-statistics4-curated','datapilot-statistics-notes'}

@pytest.fixture
def rstats_books(client):
    rows=[]
    for package in PACKAGES:
        rows.extend(json.loads((KNOWLEDGE/package/'chunks.json').read_text(encoding='utf-8')))
    with SessionLocal() as db:
        publish(db,rows);db.commit()
    try:yield rows
    finally:
        with SessionLocal() as db:
            db.execute(update(KnowledgeChunk).where(KnowledgeChunk.source_id.in_(SOURCES)).values(active=False));db.commit()

@pytest.mark.parametrize('domain,question,expected',[
    ('r','R向量类型转换as.numeric为什么把字符型转换成缺失？','r4-carp-types'),
    ('r','data.frame取列，df[与双中括号有什么区别？','r4-carp-frame'),
    ('r','逻辑筛选时&&与&是不是都逐元素？','r4-carp-logical'),
    ('r','is.na和== NA判断缺失值，na.rm会修改原对象吗？','r4-carp-missing'),
    ('r','向量化长度不一致时会怎样循环回收？','r4-carp-vector'),
    ('r','dplyr filter(score >= 60)保留缺失行吗？','r4-carp-filter'),
    ('r','group_by分组与summarise组均值汇总、n()和非缺失计数怎么理解？','r4-carp-summarise'),
    ('r','pivot_longer宽表长表names_to values_to怎样对应？','r4-carp-pivot'),
    ('r','lm(y ~ x1 + x2)公式加号与I(x1+x2)的区别？','r4-note-formula'),
    ('r','na.action na.omit和na.exclude影响哪些完整观测？','r4-note-lm-missing'),
    ('r','factor内部编码为什么as.numeric(f)不是标签数值？','r4-note-factor'),
    ('statistics','一名学生前后两次测量，每行统计单位和独立样本量怎么定？','stats-oi-unit'),
    ('statistics','随机抽样与随机分配的研究设计对因果有什么区别？','stats-oi-design'),
    ('statistics','便利样本代表性和选择偏倚能靠扩大样本修复吗？','stats-oi-sampling'),
    ('statistics','95%置信区间的覆盖率是参数落进固定区间的概率吗？','stats-oi-ci'),
    ('statistics','p值是原假设为真的概率吗，不显著代表没有效应吗？','stats-oi-pvalue'),
    ('statistics','同一人前后测是配对t还是独立样本t检验，差值怎么考虑？','stats-oi-paired'),
    ('statistics','R²拟合优度能代表预测准确或者因果吗？','stats-oi-r2'),
    ('statistics','线性假设与残差正态、独立性、异方差诊断怎么计划？','stats-oi-diagnostics'),
    ('statistics','逻辑回归logistic几率比odds与概率、风险比有何区别？','stats-oi-logistic'),
    ('statistics','数据清理缺失机制如何检查，能按固定比例删除或填0吗？','stats-note-cleaning'),
])
def test_rstats_materials_answer_chinese_queries(rstats_books,domain,question,expected):
    docs=retrieve(domain,question)['documents']
    assert expected in {d['id'] for d in docs}
    assert all(domain in d['domains'] for d in docs) and len(docs)<=3

def test_rstats_licensed_materials_have_pinned_source_and_valid_manifest(rstats_books):
    assert len(rstats_books)==32
    for package in PACKAGES:
        folder=KNOWLEDGE/package
        manifest=json.loads((folder/'source_manifest.json').read_text(encoding='utf-8'))
        rows=json.loads((folder/'chunks.json').read_text(encoding='utf-8'))
        assert set(manifest)=={r['id'] for r in rows}
        assert (folder/'UPSTREAM-LICENSE.md').exists()
        for row in rows:
            ChunkIn.model_validate(row)
            assert len(row['body'])<=1000, '引用摘要应完整保留来源和知识点'
            assert 'creativecommons.org/licenses/' in row['body']
            assert '非官方' in row['body'] or row['id']=='stats-note-cleaning'
            if 'upstream_path' in manifest[row['id']]:
                source=manifest[row['id']]
                assert len(source['revision'])==40 and len(source['sha256'])==64 and source['line']>0
                assert source['revision'] in row['body']
                assert '非官方译本' in row['body']
            if row['source_id']=='openintro-statistics4-curated':
                assert row['title']=='DataPilot 统计学习导读' and '/by-sa/3.0/' in row['body']
                assert 'Diez' in row['body'] and '2019' in row['body']

def test_publishing_rstats_keeps_existing_sources_and_is_idempotent(rstats_books):
    with SessionLocal() as db:
        before={r.id:r.content_hash for r in db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.source_id.not_in(SOURCES),KnowledgeChunk.active.is_(True))).all()}
        publish(db,rstats_books);db.commit()
        after={r.id:r.content_hash for r in db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.source_id.not_in(SOURCES),KnowledgeChunk.active.is_(True))).all()}
        assert before==after and before
        assert len(db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.source_id.in_(SOURCES),KnowledgeChunk.active.is_(True))).all())==32

def test_rstats_sources_do_not_leak_between_specialists(rstats_books):
    for domain in ('sql','r','statistics'):
        docs=retrieve(domain,'group_by pivot_longer factor 置信区间 配对t 逻辑回归 p值')['documents']
        assert all(domain in d['domains'] for d in docs)
        if domain=='sql':assert all(d['source_id'] not in SOURCES for d in docs)
        elif domain=='r':assert all(d['source_id'] not in {'openintro-statistics4-curated','datapilot-statistics-notes'} for d in docs)
        else:assert all(d['source_id'] not in {'carpentries-r-novice','datapilot-r4-notes'} for d in docs)

def test_cross_domain_rstats_reply_preserves_real_sources_and_private_exercise(rstats_books,client,scene,monkeypatch):
    h,_,_=scene;original=StubClient.chat
    def cite(self,messages):
        instruction=messages[0]['content'];out=json.loads(original(self,messages))
        if 'AGENT:r' in instruction:
            assert 'r4-note-formula' in str(messages)
            out['source_ids']=['r4-note-formula']
        elif 'AGENT:statistics' in instruction:
            assert 'stats-oi-logistic' in str(messages)
            out['source_ids']=['stats-oi-logistic']
        elif 'AGENT:compose' in instruction:out['source_ids']=['stats-oi-logistic','r4-note-formula']
        return json.dumps(out,ensure_ascii=False)
    monkeypatch.setattr(StubClient,'chat',cite)
    send(client,h,'跨领域：统计逻辑回归logistic二分类，再解释R lm(公式加号与交互。','practice')
    t=wait(client,h)['turns'][-1]
    assert t['status']=='completed'
    assert {r['source_id'] for r in t['sources']}=={'openintro-statistics4-curated','datapilot-r4-notes'}
    assert all(r['content_hash'] and 'creativecommons.org/licenses/' in r['excerpt'] for r in t['sources'])
    assert [r['domain'] for r in t['retrieval']]==['statistics','r']
    # 私有练习仍不进入教材；题面与引用都不能公开完整参考解法。
    assert '只应在明确请求后显示的完整参考解法' not in json.dumps(t,ensure_ascii=False)
    with SessionLocal() as db:
        assert all('只应在明确请求后显示的完整参考解法' not in b for b in db.scalars(select(KnowledgeChunk.body)))
