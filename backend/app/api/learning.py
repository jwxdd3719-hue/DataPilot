"""学习主题中的教学轮次、图片与受控学习材料。"""
import threading
import re
from datetime import datetime, timezone
from typing import Literal
from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.config import settings
from app.core.errors import AppError
from app.core.security import get_current_user, owned_project
from app.db import models as m
from app.db.base import get_db
from app.services.learning import public_turn, public_material, image_meta, drive_turn, activate_material, grade_check
from app.services.conversations import DRAFT_TITLE, derive_title
from app.services.learning_images import inspect_image
from app.agents.teaching import StudyCard

router=APIRouter(prefix="/api/learning",tags=["learning"])

class TurnIn(BaseModel):
    client_id: str = Field(min_length=1,max_length=80)
    text: str = Field(default="",max_length=8000)
    action: Literal["message","example","practice","card","summary","feedback"]="message"
    material_id: str | None = None
    architecture: Literal["multi","single"] | None = None
    image_ids: list[str]=Field(default_factory=list,max_length=3)
    @model_validator(mode="after")
    def nonempty(self):
        self.text=self.text.strip()
        if not self.text and not self.image_ids:raise ValueError("请输入问题或添加图片")
        if len(set(self.image_ids))!=len(self.image_ids):raise ValueError("图片不能重复")
        return self

def owned_resource(db,cls,rid,user,lock=False):
    resource=db.scalar(select(cls).where(cls.id==rid).with_for_update()) if lock else db.get(cls,rid)
    project=db.get(m.Project,resource.project_id) if resource else None
    if project is None or project.user_id!=user.id:raise AppError(404,"NOT_FOUND","学习内容不存在")
    return resource

def require_current(db,pid,lock=False):
    query=select(m.LearningConversation).where(m.LearningConversation.project_id==pid)
    if lock:
        # 加了锁还必须是真读：依赖层早先已把同一行放进 identity map，不覆盖就会拿删除前的旧状态放行写入。
        query=query.with_for_update().execution_options(populate_existing=True)
    conversation=db.scalar(query)
    if settings.teaching_mode and conversation is None:
        raise AppError(410,"ARCHIVE_READ_ONLY","历史学习主题为只读，请回到主对话")
    if conversation is not None and conversation.deleted_at is not None:
        raise AppError(404,"NOT_FOUND","学习内容不存在")
    if conversation is not None and conversation.archived_at is not None:
        raise AppError(410,"ARCHIVE_READ_ONLY","这个会话已归档，请新建会话后继续")

def require_writable(db,pid):
    """写库前的最后一道闸：用删除会话的同一把会话行锁读状态，封掉"校验已过、删除先落库、写入才落"这段窗口。"""
    return require_current(db,pid,lock=True)

def lock_topic(db,pid):
    require_current(db,pid)
    project=db.scalar(select(m.Project).where(m.Project.id==pid).with_for_update())
    conversation=db.scalar(select(m.LearningConversation).where(m.LearningConversation.project_id==pid)) if project else None
    if conversation is None:
        active=db.scalar(select(m.LearningTurn.id).where(m.LearningTurn.project_id==pid,m.LearningTurn.status=="processing"))
    else:
        # 会话可以并存，但同一账号一次只跑一轮：先锁用户行，再检查在途轮次。
        db.scalar(select(m.User).where(m.User.id==conversation.user_id).with_for_update())
        active=db.scalar(select(m.LearningTurn.id).join(
            m.LearningConversation,m.LearningConversation.project_id==m.LearningTurn.project_id
        ).where(m.LearningConversation.user_id==conversation.user_id,m.LearningTurn.status=="processing"))
    if active:raise AppError(409,"LEARNING_BUSY","老师正在回复，请稍后再发送")

def launch(tid):
    threading.Thread(target=drive_turn,args=(tid,),daemon=True).start()

@router.get("/models")
def models(_:m.User=Depends(get_current_user)):
    """可选模型与当前生效档位；前端只渲染这里返回的模型，不提供自由输入。"""
    from app.services.model_settings import current_llm_settings
    return current_llm_settings()

@router.get("/projects/{pid}/turns")
def list_turns(project:m.Project=Depends(owned_project),db:Session=Depends(get_db)):
    turns=db.scalars(select(m.LearningTurn).where(m.LearningTurn.project_id==project.id).order_by(m.LearningTurn.created_at,m.LearningTurn.id)).all()
    materials=db.scalars(select(m.LearningMaterial).where(m.LearningMaterial.project_id==project.id).order_by(m.LearningMaterial.created_at,m.LearningMaterial.id)).all()
    legacy=db.scalar(select(m.AnalysisRun.id).where(m.AnalysisRun.project_id==project.id).limit(1)) is not None
    return {"turns":[public_turn(db,t) for t in turns],"materials":[public_material(a) for a in materials],"legacy_archive":legacy}

@router.post("/projects/{pid}/turns",status_code=202)
def send_turn(body:TurnIn,project:m.Project=Depends(owned_project),db:Session=Depends(get_db)):
    db.scalar(select(m.Project).where(m.Project.id==project.id).with_for_update())
    existing=db.scalar(select(m.LearningTurn).where(m.LearningTurn.project_id==project.id,m.LearningTurn.client_id==body.client_id))
    if existing:
        if body.architecture:
            first=db.scalar(select(m.LearningAgentCall).where(m.LearningAgentCall.turn_id==existing.id).order_by(m.LearningAgentCall.created_at))
            saved_architecture="single" if first and first.slot.startswith("single_") else "multi"
            if first and saved_architecture!=body.architecture:raise AppError(409,"CLIENT_ID_CONFLICT","该发送标识已用于另一种教学架构")
        saved_ids=list(db.scalars(select(m.LearningImage.id).where(m.LearningImage.turn_id==existing.id)).all())
        cached=body.action in ("message","feedback") and existing.action in ("hint","answer")
        same_action=existing.action==body.action or cached
        same_material=existing.material_id==body.material_id or (cached and body.material_id is None)
        if existing.text!=body.text or not same_action or not same_material or sorted(saved_ids)!=sorted(body.image_ids):
            raise AppError(409,"CLIENT_ID_CONFLICT","该发送标识已用于另一条消息")
        return public_turn(db,existing)
    lock_topic(db,project.id)
    images=[]
    if len(body.image_ids)>settings.learning_max_images:raise AppError(400,"IMAGE_LIMIT","每条消息最多3张图片")
    for aid in body.image_ids:
        a=db.scalar(select(m.LearningImage).where(m.LearningImage.id==aid).with_for_update())
        if a is None or a.project_id!=project.id or a.turn_id is not None:raise AppError(404,"NOT_FOUND","图片不存在或已经发送")
        images.append(a)
    if body.material_id:
        selected=db.get(m.LearningMaterial,body.material_id)
        if selected is None or selected.project_id!=project.id:raise AppError(404,"NOT_FOUND","学习材料不存在")
    conversation=db.scalar(select(m.LearningConversation).where(m.LearningConversation.project_id==project.id))
    if conversation and body.action in ("message","feedback") and not body.image_ids:
        # 明确的提示/答案指令读取缓存，不再发起模型调用；复杂请求仍交由主Agent。
        from app.services.material_intent import cached_material_action
        cache_action=cached_material_action(body.text)
        if not body.material_id and re.search(r"刚才|之前|前面|那道|旧题",body.text):
            cache_action=None  # 旧题指代交主Agent定位，不能误用当前练习的私有答案。
        mid=body.material_id or conversation.state.get("active_material_id")
        selected=db.get(m.LearningMaterial,mid) if mid else None
        if cache_action and selected and selected.project_id==project.id and selected.kind=="exercise":
            body.action=cache_action;body.material_id=mid
    t=m.LearningTurn(project_id=project.id,client_id=body.client_id,text=body.text,action=body.action,material_id=body.material_id)
    db.add(t);db.flush()
    if conversation and t.action not in ("hint","answer"):
        engine=body.architecture or settings.agent_architecture
        db.add(m.LearningAgentCall(turn_id=t.id,slot="single_prepare" if engine=="single" else "master",agent="single" if engine=="single" else "master",task="理解问题并选择专业模块" if engine=="single" else "理解问题并调度"))
    for a in images:a.turn_id=t.id
    # 草稿名（含迁移前的空标题）才算“还没起过名字”：显式命名过的会话不会被后续提问覆盖。
    if conversation and conversation.title in ("", DRAFT_TITLE):conversation.title=derive_title(body.text)
    project.updated_at=datetime.now(timezone.utc)
    db.commit();out=public_turn(db,t);launch(t.id);return out

@router.post("/turns/{tid}/retry",status_code=202)
def retry(tid:str,user:m.User=Depends(get_current_user),db:Session=Depends(get_db)):
    t=owned_resource(db,m.LearningTurn,tid,user)
    lock_topic(db,t.project_id)
    db.refresh(t)
    if t.status!="error":raise AppError(409,"RETRY_CONFLICT","只有失败的回复可以重试")
    t.status="processing";t.error=None;db.commit();out=public_turn(db,t);launch(t.id);return out

@router.post("/projects/{pid}/images",status_code=201)
async def upload_image(file:UploadFile=File(...),project:m.Project=Depends(owned_project),db:Session=Depends(get_db)):
    limit=settings.learning_image_mb*1024*1024
    data=await file.read(limit+1)
    await file.close()
    if len(data)>limit:raise AppError(413,"IMAGE_TOO_LARGE","单张图片不超过10MB")
    mime=inspect_image(data)
    require_writable(db,project.id)  # 读请求体不占锁，锁只在写入这一段持有
    a=m.LearningImage(project_id=project.id,name=(file.filename or "图片")[:200],mime=mime,data=data)
    db.add(a);db.commit();return image_meta(a)

@router.get("/images/{aid}")
def image(aid:str,user:m.User=Depends(get_current_user),db:Session=Depends(get_db)):
    a=owned_resource(db,m.LearningImage,aid,user)
    return Response(a.data,media_type=a.mime,headers={"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"})

@router.delete("/images/{aid}",status_code=204)
def remove_image(aid:str,user:m.User=Depends(get_current_user),db:Session=Depends(get_db)):
    a=owned_resource(db,m.LearningImage,aid,user,lock=True)
    require_current(db,a.project_id)
    if a.turn_id is not None:raise AppError(409,"IMAGE_SENT","已发送图片保留在对话中")
    db.delete(a);db.commit()

class CheckIn(BaseModel):
    choice: int | None = Field(default=None,ge=0,lt=4)
    dismiss: bool = False
    @model_validator(mode="after")
    def answered_or_skipped(self):
        if not self.dismiss and self.choice is None:raise ValueError("请选择一个选项")
        return self

@router.post("/materials/{mid}/check")
def grade_check_choice(mid:str,body:CheckIn,user:m.User=Depends(get_current_user),db:Session=Depends(get_db)):
    """V1.6.0 起不再新生成检查点，此路由只服务旧会话里已发布的卡片；新材料会以“该材料不是理解检查点”拒绝。"""
    a=owned_resource(db,m.LearningMaterial,mid,user)
    lock_topic(db,a.project_id)
    db.refresh(a)
    if a.kind!="check":raise AppError(400,"MATERIAL_TYPE","该材料不是理解检查点")
    try:out=grade_check(db,a,choice=body.choice,dismiss=body.dismiss)
    except ValueError as exc:raise AppError(400,"VALIDATION",str(exc))
    db.commit()
    from app.services.cache_metrics import emit
    emit("application","check_graded",material_id=a.id,verdict=out["verdict"],step=a.content.get("step"))
    return out

@router.post("/materials/{mid}/{action}")
def reveal(mid:str,action:Literal["hint","answer"],user:m.User=Depends(get_current_user),db:Session=Depends(get_db)):
    a=owned_resource(db,m.LearningMaterial,mid,user)
    lock_topic(db,a.project_id)
    db.refresh(a)
    if a.kind!="exercise":raise AppError(400,"MATERIAL_TYPE","该材料不是练习题")
    content=dict(a.content)
    if action=="hint":
        shown=list(content.get("revealed_hints",[]));hints=a.private_data.get("hints",[])
        if len(shown)>=len(hints):return public_material(a)
        shown.append(hints[len(shown)]);content["revealed_hints"]=shown
        reply=f"**{a.title} · 提示 {len(shown)}**\n\n"+shown[-1]
    else:
        if content.get("answer_revealed"):return public_material(a)
        content["answer_revealed"]=True;content["answer"]=a.private_data.get("answer","")
        reply=f"**{a.title} · 参考答案（根据你的请求展开）**\n\n"+content["answer"]
    a.content=content
    activate_material(db,a)
    import uuid
    db.add(m.LearningTurn(project_id=a.project_id,client_id=str(uuid.uuid4()),text="再提示一步" if action=="hint" else "查看参考答案",action=action,material_id=a.id,status="completed",reply=reply,topic=content.get("knowledge","")))
    db.commit()
    from app.services.cache_metrics import emit
    emit("application","material_reuse",action=action,material_id=a.id,entry="button")
    return public_material(a)


@router.patch("/materials/{mid}")
def edit_card(mid:str,body:StudyCard,user:m.User=Depends(get_current_user),db:Session=Depends(get_db)):
    a=owned_resource(db,m.LearningMaterial,mid,user)
    lock_topic(db,a.project_id)
    if a.kind!="study_card":raise AppError(400,"MATERIAL_TYPE","仅分析思路卡可以编辑")
    if any(len(v)>4000 for v in body.model_dump().values()):raise AppError(400,"VALIDATION","每项不超过4000字")
    a.content=body.model_dump();db.commit();return public_material(a)


@router.get("/projects/{pid}/archive")
def read_archive(project:m.Project=Depends(owned_project),db:Session=Depends(get_db)):
    from app.core.storage import abspath
    messages=db.scalars(select(m.Message).where(m.Message.project_id==project.id).order_by(m.Message.created_at)).all()
    reports=db.scalars(select(m.Artifact).where(m.Artifact.project_id==project.id,m.Artifact.kind=="report").order_by(m.Artifact.created_at.desc())).all()
    archived=[]
    for a in reports:
        path=abspath(a.uri)
        archived.append({"id":a.id,"status":a.status,"created_at":a.created_at,"markdown":path.read_text(encoding="utf-8")[:200000] if path.exists() else "原始报告文件不可用"})
    return {"messages":[{"role":a.role,"content":a.content} for a in messages],"reports":archived}
