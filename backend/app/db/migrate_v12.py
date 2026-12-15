"""V1.2 可重复执行的增量建表迁移。无破坏性 ALTER，无旧行回填。"""
from app.db.base import engine
from app.db.models import LearningConversation, LearningAgentCall

def migrate():
    LearningConversation.__table__.create(engine,checkfirst=True)
    LearningAgentCall.__table__.create(engine,checkfirst=True)

if __name__=="__main__":migrate()
