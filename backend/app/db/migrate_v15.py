"""V1.5 会话化增量迁移：会话标题/置顶/归档/删除列、调用用量列、解除 user_id 唯一约束、旧数据并入默认会话。可重复执行。

只做加法与唯一约束解除，不删数据：老库升级后原有主对话仍在，只是多了一个标题，
用户可以在它之上继续新建会话（产品决策见 DECISIONS D-V1.5.0-01）。
"""
from sqlalchemy import text

from app.db.base import engine


def migrate():
    with engine.begin() as conn:
        conn.execute(text(
            "ALTER TABLE learning_conversations ADD COLUMN IF NOT EXISTS title TEXT NOT NULL DEFAULT ''"
        ))
        conn.execute(text(
            "ALTER TABLE learning_conversations ADD COLUMN IF NOT EXISTS pinned BOOLEAN NOT NULL DEFAULT false"
        ))
        conn.execute(text("ALTER TABLE learning_conversations ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ"))
        conn.execute(text("ALTER TABLE learning_conversations ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ"))
        for name in conn.execute(text(
            "SELECT con.conname FROM pg_constraint con "
            "JOIN pg_attribute a ON a.attrelid=con.conrelid AND a.attnum = ANY(con.conkey) "
            "WHERE con.conrelid='learning_conversations'::regclass AND con.contype='u' "
            "AND a.attname='user_id' AND cardinality(con.conkey)=1"
        )).scalars():
            conn.execute(text(f'ALTER TABLE learning_conversations DROP CONSTRAINT "{name}"'))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_learning_conversations_user_id ON learning_conversations (user_id)"
        ))
        for definition in (
            "ADD COLUMN IF NOT EXISTS llm_calls INTEGER NOT NULL DEFAULT 0",
            "ADD COLUMN IF NOT EXISTS input_tokens INTEGER",
            "ADD COLUMN IF NOT EXISTS cache_hit_tokens INTEGER",
            "ADD COLUMN IF NOT EXISTS cache_miss_tokens INTEGER",
            "ADD COLUMN IF NOT EXISTS output_tokens INTEGER",
            "ADD COLUMN IF NOT EXISTS reasoning_tokens INTEGER",
            "ADD COLUMN IF NOT EXISTS model TEXT",
            "ADD COLUMN IF NOT EXISTS effort TEXT",
        ):
            conn.execute(text(f"ALTER TABLE learning_agent_calls {definition}"))
        conn.execute(text(
            "UPDATE learning_conversations SET title='默认会话' "
            "WHERE title='' AND deleted_at IS NULL AND archived_at IS NULL"
        ))


if __name__ == "__main__":
    migrate()
