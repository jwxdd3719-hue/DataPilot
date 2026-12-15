"""已审核MySQL教材的真实发布、中文召回、领域隔离及引用溯源。"""
import json
from pathlib import Path
import pytest
from sqlalchemy import select, update
from app.db.base import SessionLocal
from app.db.models import KnowledgeChunk
from app.services.knowledge import ChunkIn,publish,retrieve,source_metadata
from app.agents.llm import StubClient
from tests.test_conversation import scene,send,wait

MATERIAL=Path(__file__).resolve().parents[1]/'knowledge/mysql8/chunks.json'
SOURCES={'wikibooks-mysql-queries','datapilot-mysql8-notes'}

@pytest.fixture
def mysql_book(client):
    rows=json.loads(MATERIAL.read_text(encoding='utf-8'))
    with SessionLocal() as db:
        publish(db,rows);db.commit()
    try:yield rows
    finally:
        with SessionLocal() as db:
            db.execute(update(KnowledgeChunk).where(KnowledgeChunk.source_id.in_(SOURCES)).values(active=False));db.commit()

@pytest.mark.parametrize('question,expected',[
    ('MySQL WHERE和HAVING筛选组条件怎么分？','mysql8-wb-having'),
    ('MySQL 每页10条，LIMIT 20, 10和OFFSET分别是什么意思？','mysql8-wb-limit'),
    ('ORDER BY 排序升序降序有并列值怎么办？','mysql8-wb-order'),
    ('LEFT JOIN左连接右表条件放ON和WHERE有何不同？','mysql8-wb-left-join'),
    ('UNION ALL纵向合并为什么保留重复？','mysql8-wb-union'),
    ('ONLY_FULL_GROUP_BY报错1055，关闭严格模式好吗？','mysql8-note-full-group'),
    ('MySQL 5/2整数除法和DIV相除为什么有小数？','mysql8-note-division'),
    ('WITH公共表表达式CTE是不是临时表？','mysql8-note-cte'),
    ('窗口函数ROW_NUMBER OVER PARTITION BY如何组内排名？','mysql8-note-window'),
])
def test_mysql_chinese_queries_retrieve_expected_material(mysql_book,question,expected):
    docs=retrieve('sql',question)['documents']
    assert expected in {doc['id'] for doc in docs}
    assert all(d['domains']==['sql'] for d in docs)

def test_mysql_package_is_attributed_versioned_and_idempotent(mysql_book):
    assert len(mysql_book)==16
    for row in mysql_book:
        ChunkIn.model_validate(row)
        assert row['domains']==['sql'] and 'MySQL 8.0/8.4' in row['body']
        assert 'https://creativecommons.org/licenses/by-sa/4.0/' in row['body'][:1000]
        if row['source_id']=='wikibooks-mysql-queries':
            assert 'oldid=3678607' in row['body'][:1000] and 'action=history' in row['body'][:1000]
        else:assert '自编' in row['body'] and '非手册摘录' in row['body']
    with SessionLocal() as db:
        previous=db.get(KnowledgeChunk,mysql_book[0]['id']).content_hash
        publish(db,mysql_book);db.commit()
        assert db.get(KnowledgeChunk,mysql_book[0]['id']).content_hash==previous
        assert len(db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.source_id.in_(SOURCES),KnowledgeChunk.active.is_(True))).all())==16

def test_mysql_material_does_not_enter_other_specialists(mysql_book):
    for domain in ('r','statistics'):
        docs=retrieve(domain,'CTE WITH窗口函数ROW_NUMBER ONLY_FULL_GROUP_BY')['documents']
        assert all(d['source_id'] not in SOURCES for d in docs)

def test_mysql_real_book_reference_reaches_public_turn(mysql_book,scene,monkeypatch,client):
    h,_,_=scene
    original=StubClient.chat
    def cite(self,messages):
        out=json.loads(original(self,messages))
        if 'AGENT:sql' in messages[0]['content']:
            assert 'mysql8-wb-limit' in str(messages)
            assert '默认按 MySQL 8.0/8.4' in messages[0]['content'] and '以其为准' in messages[0]['content']
            out['source_ids']=['mysql8-wb-limit']
        return json.dumps(out,ensure_ascii=False)
    monkeypatch.setattr(StubClient,'chat',cite)
    send(client,h,'MySQL LIMIT 20,10 分页 OFFSET的意思')
    t=wait(client,h)['turns'][-1]
    assert t['status']=='completed' and len(t['sources'])==1
    source=t['sources'][0]
    assert source['source_id']=='wikibooks-mysql-queries'
    assert 'oldid=3678607' in source['excerpt'] and 'CC BY-SA 4.0' in source['excerpt']
    assert 'LIMIT 20, 10' in source['excerpt'] and source['content_hash']


def test_current_sql_question_outweighs_verbose_agent_task(mysql_book):
    docs=retrieve('sql','已付款订单总额超过1000，WHERE和HAVING分别放哪种条件？',
        context='讲解GROUP BY聚合及分组汇总、SUM、AVG、每组一行、窗口函数、分页。结合前序订单讲解，补充小表、排序和计数；主任务仍是区分行条件与组条件。')['documents']
    assert 'mysql8-wb-having' in {d['id'] for d in docs}
    # 简短追问也仍能通过专业任务找到当前知识点。
    docs=retrieve('sql','能再解释一下吗？',context='解释CTE公共表表达式WITH命名查询步骤')['documents']
    assert 'mysql8-note-cte' in {d['id'] for d in docs}
