"""会话入口：/conversation 是兼容的“当前会话”，/conversations 提供多会话列表、管理与按会话访问。"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, tuple_, update
from sqlalchemy.orm import Session

from app.api import learning
from app.core.errors import AppError
from app.core.security import get_current_user, owned_project
from app.db import models as m
from app.db.base import get_db
from app.services.conversations import (
    PATCH_TITLE_LIMIT,
    create_conversation,
    ensure_conversation,
    list_conversations,
    lock_user,
    public_conversation,
)
from app.services.learning import public_material, public_turn
from app.services.learning_stream import events
from app.services.usage import usage_summary
from app.services import learner_profile

router=APIRouter(prefix="/api/learning",tags=["conversation"])


@router.get("/profile")
def get_profile(user=Depends(get_current_user), db: Session=Depends(get_db)):
    data = learner_profile.profile(db, user.id)
    for domain in data["domains"]:
        domain["catalog"] = [
            dict(skill=skill, scenario=scenario, review_prompt=learner_profile.REVIEW_PROMPTS[skill])
            for skill, scenario in learner_profile.SCENARIOS.items()
            if learner_profile.domain_of(skill) == domain["name"]
        ]
    for item in data["skills"] + data["untested"]:
        item["review_prompt"] = learner_profile.REVIEW_PROMPTS[item["skill"]]
    return {**data, "options": learner_profile.OPTIONS}


class PreferenceIn(BaseModel):
    key: str
    value: str | None


@router.patch("/profile/preferences")
def set_preference(body: PreferenceIn, user=Depends(get_current_user), db: Session=Depends(get_db)):
    options = learner_profile.OPTIONS.get(body.key)
    if not options or (body.value is not None and body.value not in options):
        raise AppError(400, "VALIDATION", "未知的偏好选项")
    lock_user(db, user.id)
    db.add(m.LearningEvidence(user_id=user.id, preferences={body.key: body.value}))
    db.commit()
    return get_profile(user, db)


@router.delete("/profile/skills/{skill:path}")
def reset_skill(skill: learner_profile.Skill, user=Depends(get_current_user), db: Session=Depends(get_db)):
    lock_user(db, user.id)
    db.execute(delete(m.LearningEvidence).where(
        m.LearningEvidence.user_id == user.id, m.LearningEvidence.skill == skill))
    db.commit()
    return get_profile(user, db)

def owned_conversation(user=Depends(get_current_user),db=Depends(get_db)):
    c=ensure_conversation(db,user);db.commit();return c

def current_conversation(db,cid,user,lock=False):
    """归属与存在性统一 404；已删除会话（墓碑）对外不存在。"""
    query=select(m.LearningConversation).where(m.LearningConversation.id==cid,m.LearningConversation.user_id==user.id,m.LearningConversation.deleted_at.is_(None))
    if lock:query=query.with_for_update()
    c=db.scalar(query)
    if c is None:raise AppError(404,"NOT_FOUND","会话不存在")
    return c

def history(db,c,before,limit):
    query=select(m.LearningTurn).where(m.LearningTurn.project_id==c.project_id)
    if before:
        cursor=db.get(m.LearningTurn,before)
        if cursor is None or cursor.project_id!=c.project_id:raise AppError(404,"NOT_FOUND","历史位置不存在")
        query=query.where(tuple_(m.LearningTurn.created_at,m.LearningTurn.id)<tuple_(cursor.created_at,cursor.id))
    rows=db.scalars(query.order_by(m.LearningTurn.created_at.desc(),m.LearningTurn.id.desc()).limit(limit+1)).all()
    more=len(rows)>limit;rows=rows[:limit];turns=list(reversed(rows))
    ids=[t.id for t in turns]
    materials=db.scalars(select(m.LearningMaterial).where(m.LearningMaterial.turn_id.in_(ids)).order_by(m.LearningMaterial.created_at,m.LearningMaterial.id)).all()
    rendered_turns=[public_turn(db,t) for t in turns]
    # 依赖在请求早期已加载state；后台可能刚完成轮次。
    db.refresh(c)
    # 状态只公开已确认事实与练习定位，Agent调用的原始结果永不公开。
    return {"id":c.id,"turns":rendered_turns,"materials":[public_material(a) for a in materials],"state":c.state,"next_cursor":rows[-1].id if more else None}

@router.post("/conversation")
def bootstrap(c=Depends(owned_conversation)):
    return {"id":c.id}

@router.get("/conversation")
def legacy_history(before:str|None=None,limit:int=Query(40,ge=1,le=60),c=Depends(owned_conversation),db:Session=Depends(get_db)):
    return history(db,c,before,limit)

@router.post("/conversation/turns",status_code=202)
def send(body:learning.TurnIn,c=Depends(owned_conversation),db:Session=Depends(get_db)):
    return learning.send_turn(body,db.get(m.Project,c.project_id),db)

@router.post("/conversation/images",status_code=201)
async def upload(file:UploadFile=File(...),c=Depends(owned_conversation),db:Session=Depends(get_db)):
    return await learning.upload_image(file,db.get(m.Project,c.project_id),db)

class ConversationIn(BaseModel):
    title: str|None=Field(default=None,max_length=PATCH_TITLE_LIMIT)

class ConversationPatch(BaseModel):
    title: str|None=Field(default=None,max_length=PATCH_TITLE_LIMIT)
    pinned: bool|None=None

@router.get("/conversations")
def conversations(archived:bool=Query(False),user=Depends(get_current_user),db:Session=Depends(get_db)):
    return {"items":list_conversations(db,user,archived=archived)}

@router.post("/conversations",status_code=201)
def new_conversation(body:ConversationIn,user=Depends(get_current_user),db:Session=Depends(get_db)):
    c=create_conversation(db,user,body.title);db.commit();return public_conversation(c)

@router.get("/conversations/{cid}")
def conversation(cid:str,user=Depends(get_current_user),db:Session=Depends(get_db),before:str|None=None,limit:int=Query(40,ge=1,le=60)):
    return history(db,current_conversation(db,cid,user),before,limit)

@router.get("/conversations/{cid}/usage")
def conversation_usage(cid:str,user=Depends(get_current_user),db:Session=Depends(get_db)):
    return usage_summary(db,current_conversation(db,cid,user))

@router.patch("/conversations/{cid}")
def patch_conversation(cid:str,body:ConversationPatch,user=Depends(get_current_user),db:Session=Depends(get_db)):
    if body.title is None and body.pinned is None:raise AppError(400,"VALIDATION","请至少指定标题或置顶状态")
    c=current_conversation(db,cid,user,lock=True)
    title=(body.title or "").strip()
    if body.title is not None and not title:raise AppError(400,"VALIDATION","会话标题不能为空")
    if title:c.title=title[:PATCH_TITLE_LIMIT]
    if body.pinned is not None:c.pinned=body.pinned
    db.commit();return public_conversation(c)

@router.post("/conversations/{cid}/archive")
def archive_conversation(cid:str,user=Depends(get_current_user),db:Session=Depends(get_db)):
    c=current_conversation(db,cid,user,lock=True)
    lock_user(db,user.id)
    if c.archived_at is None:c.archived_at=datetime.now(timezone.utc);c.pinned=False
    db.commit();return public_conversation(c)

@router.post("/conversations/{cid}/restore")
def restore_conversation(cid:str,user=Depends(get_current_user),db:Session=Depends(get_db)):
    c=current_conversation(db,cid,user,lock=True)
    lock_user(db,user.id)
    c.archived_at=None
    db.commit();return public_conversation(c)

@router.delete("/conversations/{cid}",status_code=204)
def delete_conversation(cid:str,user=Depends(get_current_user),db:Session=Depends(get_db)):
    """删除即清空内容：轮次、材料与图片二进制随项目级联移除，只留无内容的墓碑行。

    题图按 project_id 单独清：未发送的附件 turn_id 为空，删轮次的级联带不走它，
    而容器 project 只改成墓碑不删行，数据库级 CASCADE 也不会触发。
    """
    c=current_conversation(db,cid,user,lock=True)
    lock_user(db,user.id)
    if db.scalar(select(m.LearningTurn.id).where(m.LearningTurn.project_id==c.project_id,m.LearningTurn.status=="processing")):
        raise AppError(409,"LEARNING_BUSY","这个会话正在回复中，请等回复结束后再删除")
    db.execute(delete(m.LearningImage).where(m.LearningImage.project_id==c.project_id))
    db.execute(delete(m.LearningTurn).where(m.LearningTurn.project_id==c.project_id))
    db.execute(update(m.Project).where(m.Project.id==c.project_id).values(status="deleted",updated_at=datetime.now(timezone.utc)))
    c.deleted_at=datetime.now(timezone.utc);c.pinned=False;c.title="";c.state={}
    db.commit()

@router.post("/conversations/{cid}/turns",status_code=202)
def send_in_conversation(cid:str,body:learning.TurnIn,user=Depends(get_current_user),db:Session=Depends(get_db)):
    c=current_conversation(db,cid,user)
    return learning.send_turn(body,db.get(m.Project,c.project_id),db)

@router.get("/conversations/{cid}/turns/{tid}/events")
def turn_events(cid:str,tid:str,user=Depends(get_current_user),db:Session=Depends(get_db)):
    c=current_conversation(db,cid,user)
    turn_id=db.scalar(select(m.LearningTurn.id).where(
        m.LearningTurn.id==tid,m.LearningTurn.project_id==c.project_id,
    ))
    if turn_id is None:
        raise AppError(404,"NOT_FOUND","回复不存在")
    db.rollback()
    return StreamingResponse(
        events(turn_id),media_type="text/event-stream",
        headers={"Cache-Control":"no-cache, no-store","X-Accel-Buffering":"no"},
    )

@router.post("/conversations/{cid}/images",status_code=201)
async def upload_in_conversation(cid:str,file:UploadFile=File(...),user=Depends(get_current_user),db:Session=Depends(get_db)):
    c=current_conversation(db,cid,user)
    return await learning.upload_image(file,db.get(m.Project,c.project_id),db)

@router.get("/archives")
def archives(user=Depends(get_current_user),db=Depends(get_db)):
    projects=db.scalars(select(m.Project).where(m.Project.user_id==user.id,m.Project.status!="learning_internal",m.Project.status!="deleted").order_by(m.Project.updated_at.desc())).all()
    return {"items":[{"id":p.id,"name":p.name,"updated_at":p.updated_at} for p in projects]}

@router.get("/archives/{pid}")
def archive(project:m.Project=Depends(owned_project),db:Session=Depends(get_db)):
    if project.status=="learning_internal":raise AppError(404,"NOT_FOUND","存档不存在")
    teaching=learning.list_turns(project,db)
    legacy=learning.read_archive(project,db)
    return {"name":project.name,**teaching,**legacy}
