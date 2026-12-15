"""V1.3基础RAG增量迁移：仅新增公共知识片段表。"""
from app.db.base import engine
from app.db.models import KnowledgeChunk
def migrate():KnowledgeChunk.__table__.create(engine,checkfirst=True)
if __name__=="__main__":migrate()
