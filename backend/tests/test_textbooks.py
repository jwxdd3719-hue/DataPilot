import pytest
from sqlalchemy import select

from app.db.base import SessionLocal
from app.db.models import KnowledgeChunk
from app.services.knowledge import retrieve, seed_knowledge


@pytest.mark.parametrize("domain,source,query,expected", [
    ("sql", "mysql-cookbook4", "联合索引最左前缀", "index"),
    ("r", "r4ds2", "pivot_longer 宽转长", "long"),
    ("statistics", "mass4", "Cox 比例风险", "cox"),
])
def test_textbook_retrieval(client, domain, source, query, expected):
    with SessionLocal() as db:
        seed_knowledge(db)
        rows = db.scalars(select(KnowledgeChunk).where(
            KnowledgeChunk.source_id == source, KnowledgeChunk.active.is_(True)
        )).all()
        assert len(rows) == 12
        assert all(row.domains == [domain] and "https://" in row.body for row in rows)
    docs = retrieve(domain, query)["documents"]
    assert docs[0]["id"] == f"{source}-{expected}"
    assert all(domain in doc["domains"] for doc in docs)
