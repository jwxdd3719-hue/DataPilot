"""会话的创建、归属与公开视图；一个账号可以有多个互不共享记忆的会话。

会话的记忆只存在自己的 state 里，容器 project 与会话一一对应，
因此 ownership、client_id 幂等与行锁沿用项目级机制即可成立。
"""
from sqlalchemy import func, select

from app.db import models as m

DEFAULT_TITLE = "默认会话"
DRAFT_TITLE = "新会话"
IMAGE_TITLE = "图片提问"
TITLE_LIMIT = 24
PATCH_TITLE_LIMIT = 60


def lock_user(db, user_id) -> None:
    db.scalar(select(m.User).where(m.User.id == user_id).with_for_update())


def _create(db, user, title: str) -> m.LearningConversation:
    project = m.Project(user_id=user.id, name="DataPilot 会话", description="内部教学容器", status="learning_internal")
    db.add(project)
    db.flush()
    conversation = m.LearningConversation(user_id=user.id, project_id=project.id, title=title, state={})
    db.add(conversation)
    db.flush()
    return conversation


def ensure_conversation(db, user) -> m.LearningConversation:
    """兼容入口：取该用户最近的可用会话，没有（或都归档了）就新建一个；用户行锁防双标签页重复创建。"""
    lock_user(db, user.id)
    active = db.scalar(
        select(m.LearningConversation)
        .where(
            m.LearningConversation.user_id == user.id,
            m.LearningConversation.deleted_at.is_(None),
            m.LearningConversation.archived_at.is_(None),
        )
        .order_by(m.LearningConversation.created_at.desc())
        .limit(1)
    )
    if active is not None:
        return active
    ever = db.scalar(
        select(m.LearningConversation.id)
        .where(m.LearningConversation.user_id == user.id, m.LearningConversation.deleted_at.is_(None))
        .limit(1)
    )
    return _create(db, user, DRAFT_TITLE if ever else DEFAULT_TITLE)


def create_conversation(db, user, title: str | None = None) -> m.LearningConversation:
    lock_user(db, user.id)
    # 空串是迁移前旧行的标记（migrate_v15 每次启动都会回填成"默认会话"），新会话一律写入可读标题。
    return _create(db, user, (title or DRAFT_TITLE).strip()[:PATCH_TITLE_LIMIT] or DRAFT_TITLE)


def list_conversations(db, user, *, archived: bool = False) -> list[dict]:
    """会话列表按置顶与最近活动排序；archived=True 只回归档会话，供恢复入口使用。"""
    stats = (
        select(
            m.LearningTurn.project_id.label("project_id"),
            func.count().label("turns"),
            func.max(m.LearningTurn.created_at).label("last_at"),
            func.count().filter(m.LearningTurn.status == "processing").label("pending"),
            func.count().filter(m.LearningTurn.action == "practice").label("practice"),
        )
        .group_by(m.LearningTurn.project_id)
        .subquery()
    )
    rows = db.execute(
        select(m.LearningConversation, stats.c.turns, stats.c.last_at, stats.c.pending, stats.c.practice)
        .outerjoin(stats, stats.c.project_id == m.LearningConversation.project_id)
        .where(
            m.LearningConversation.user_id == user.id,
            m.LearningConversation.deleted_at.is_(None),
            m.LearningConversation.archived_at.is_not(None) if archived else m.LearningConversation.archived_at.is_(None),
        )
        .order_by(
            m.LearningConversation.pinned.desc(),
            func.coalesce(stats.c.last_at, m.LearningConversation.created_at).desc(),
        )
    ).all()
    return [
        public_conversation(c, turns=turns, last_turn_at=last_at, pending=pending, practice=practice)
        for c, turns, last_at, pending, practice in rows
    ]


def public_conversation(c, *, turns: int = 0, last_turn_at=None, pending: int = 0, practice: int = 0) -> dict:
    return {
        "id": c.id,
        "title": c.title or DRAFT_TITLE,
        "pinned": c.pinned,
        "archived_at": c.archived_at,
        "created_at": c.created_at,
        "turn_count": turns or 0,
        "last_turn_at": last_turn_at or c.created_at,
        "pending": pending or 0,
        "practice": practice or 0,
    }


def derive_title(text: str) -> str:
    """会话标题取本轮提问的开头，纯本地截断，不调用模型也不改写语义。"""
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return IMAGE_TITLE
    return cleaned if len(cleaned) <= TITLE_LIMIT else cleaned[:TITLE_LIMIT] + "…"
