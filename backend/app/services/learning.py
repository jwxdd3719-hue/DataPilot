"""教学持久化与上下文；答案与提示仅在明确请求后公开。"""
import base64
import json
import logging
from copy import deepcopy
from datetime import datetime, timezone
from sqlalchemy import select, tuple_
from app.db import models as m
from app.db.base import SessionLocal
from app.agents.teaching import teaching_graph
from app.agents.contract_stamp import fingerprint, ref as contract_ref
from app.services.cache_metrics import emit
from app.services import progress, turn_memory, learner_profile

logger=logging.getLogger(__name__)

def public_material(a):
    return {"id":a.id,"kind":a.kind,"title":a.title,"content":a.content,"turn_id":a.turn_id,"created_at":a.created_at,"creator_agent":a.private_data.get("creator_agent"),"problem_id":a.private_data.get("problem_id")}

def image_meta(a):
    return {"id":a.id,"name":a.name,"mime":a.mime,"url":f"/api/learning/images/{a.id}"}

def public_turn(db,t):
    images=db.execute(select(m.LearningImage.id,m.LearningImage.name,m.LearningImage.mime).where(m.LearningImage.turn_id==t.id).order_by(m.LearningImage.created_at)).all()
    calls=db.scalars(select(m.LearningAgentCall).where(m.LearningAgentCall.turn_id==t.id).order_by(m.LearningAgentCall.created_at)).all()
    sources={d["id"]:d for c in calls if c.status=="completed" for d in c.result.get("_sources",[])}
    composed=next((c for c in calls if c.slot=="compose" and c.status=="completed"),None)
    if composed:sources={k:v for k,v in sources.items() if k in composed.result.get("source_ids",[])}
    retrieval=[]
    for c in calls:
        if c.status!="completed":continue
        for item in c.result.get("_retrievals",[c.result["_retrieval"]] if "_retrieval" in c.result else []):
            retrieval.append({"domain":item.get("domain",c.agent),"status":item["status"],"method":"lexical","hits":len(item["documents"])})
    return {"sources":list(sources.values()),"retrieval":retrieval,"calls":[{"agent":c.agent,"task":c.task,"status":c.status,"duration_ms":c.duration_ms,"attempts":c.attempts} for c in calls],"material_id":t.material_id,"id":t.id,"text":t.text,"action":t.action,"reply":t.reply,"status":t.status,"mode":t.mode,"topic":t.topic,"error":t.error,"created_at":t.created_at,"images":[image_meta(a) for a in images]}

def build_context(db,turn,private=True):
    previous = db.scalars(
        select(m.LearningTurn).where(*turn_memory.prior_turns(turn))
        .order_by(m.LearningTurn.created_at.desc(), m.LearningTurn.id.desc())
        .limit(turn_memory.RECENT - 1)
    ).all()
    recent = [*reversed(previous), turn]
    messages=[]
    image_ids=set(db.scalars(select(m.LearningImage.id).where(m.LearningImage.turn_id.in_([t.id for t in recent])).order_by(m.LearningImage.created_at.desc()).limit(3)).all())
    for t in recent:
        if t.id == turn.id and not private:
            messages.extend(turn_memory.history_messages(db, turn))
        blocks=[{"type":"text","text":t.text or "请帮我理解这张图片。"}]
        for a in db.scalars(select(m.LearningImage).where(m.LearningImage.turn_id==t.id,m.LearningImage.id.in_(image_ids))).all():
            if a.id not in image_ids:continue
            blocks.append({"type":"image_url","image_url":{"url":f"data:{a.mime};base64,"+base64.b64encode(a.data).decode(),"detail":"original"}})
        messages.append({"role":"user","content":blocks})
        if t.id!=turn.id and t.status=="completed":
            messages.append({"role":"assistant","content":t.reply})
    materials=db.scalars(select(m.LearningMaterial).where(m.LearningMaterial.project_id==turn.project_id,m.LearningMaterial.created_at<=turn.created_at).order_by(m.LearningMaterial.created_at.desc()).limit(4)).all()
    if turn.material_id and not any(a.id==turn.material_id for a in materials):
        selected=db.get(m.LearningMaterial,turn.material_id)
        if selected and selected.project_id==turn.project_id:materials=[selected,*materials[:3]]
    if materials:
        # 参考答案供教师核对学生尝试，但禁止未经请求在回复中泄露。
        messages.insert(0,{"role":"system","content":"当前学习材料，延续它们而不是重复出题。未公开参考答案仅供核对学生尝试，不得未经学生请求输出："+json.dumps([{"id":a.id,"kind":a.kind,"title":a.title,"content":a.content,"creator_agent":a.private_data.get("creator_agent"),"problem_id":a.private_data.get("problem_id"),"reference":a.private_data if private else {}} for a in materials],ensure_ascii=False,default=str)})
    return messages

def drive_turn(turn_id):
    from app.services import learning_stream

    learning_stream.start(turn_id)
    try:
        with SessionLocal() as db:
            t=db.get(m.LearningTurn,turn_id)
            if t is None or t.status!="processing":return
            # 每轮记录一次契约指纹，使旧回复与旧评测证据不会被新规则重判。
            emit("application","contract_fp",turn_id=t.id,action=t.action,fp=fingerprint())
            if t.action in ("hint","answer"):
                a=db.get(m.LearningMaterial,t.material_id)
                if a is None or a.project_id!=t.project_id or a.kind!="exercise":raise ValueError("练习不存在")
                content=dict(a.content)
                if t.action=="hint":
                    shown=list(content.get("revealed_hints",[]));hints=a.private_data.get("hints",[])
                    if len(shown)<len(hints):
                        shown.append(hints[len(shown)])
                        t.reply="**"+a.title+" · 提示 "+str(len(shown))+"**\n\n"+shown[-1]
                    else:
                        t.reply="这道题的提示已经看完，可以写下尝试或主动查看参考答案。"
                    content["revealed_hints"]=shown
                else:
                    content["answer_revealed"]=True;content["answer"]=a.private_data.get("answer","")
                    t.reply="**"+a.title+" · 参考答案**\n\n"+content["answer"]
                a.content=content;activate_material(db,a)
                t.status="completed";t.error=None;db.commit()
                emit("application","material_reuse",action=t.action,turn_id=t.id,material_id=a.id)
                return
            conversation=db.scalar(select(m.LearningConversation).where(m.LearningConversation.project_id==t.project_id))
            messages=build_context(db,t,private=conversation is None)
            probe_history = []
            if conversation:
                data = learner_profile.profile(db, conversation.user_id, t.created_at)
                messages[:0] = learner_profile.context(db, conversation.user_id, t, data=data)
                probe_history = [{k: item[k] for k in ("skill", "causes", "outcome", "error_streak")}
                                 for item in data["skills"]] + data.get("diagnostics", [])
            text,action=t.text,t.action
            memory=dict(conversation.state) if conversation else {}
            selected=db.get(m.LearningMaterial,t.material_id) if t.material_id else None
            selected_public=public_material(selected) if selected else None
        orchestration=None
        if conversation:
            from app.agents.orchestrator import orchestration_graph
            from app.services.cache_metrics import call_scope
            with SessionLocal() as db:
                slots=set(db.scalars(select(m.LearningAgentCall.slot).where(m.LearningAgentCall.turn_id==turn_id)))
            engine="single" if "single_prepare" in slots else "multi"
            if engine=="single":
                from app.agents.single import single_graph
                graph=single_graph()
            else:graph=orchestration_graph()
            with call_scope(architecture=engine):
                orchestration=graph.invoke({"turn_id":turn_id,"messages":messages,"text":text,"action":action,"memory":memory,"selected":selected_public,"probe_history":probe_history})
            plan=orchestration["plan"]
            out={"reply":orchestration["reply"],"mode":orchestration.get("mode") or ("analysis_coach" if "statistics" in orchestration["results"] else "code_tutor"),"topic":plan["topic"]}
        else:
            out=teaching_graph().invoke({"messages":messages,"text":text,"action":action})["result"]
        with SessionLocal() as db:
            t=db.get(m.LearningTurn,turn_id)
            if t is None or t.status!="processing":return
            t.reply=out["reply"];t.mode=out["mode"];t.topic=out["topic"];t.status="completed";t.error=None
            if orchestration:
                conversation=db.scalar(select(m.LearningConversation).where(m.LearningConversation.project_id==t.project_id).with_for_update())
                # Copy nested JSON before editing so SQLAlchemy sees changes even when summary is identical.
                state=deepcopy(conversation.state);problems=list(state.get("problems",[]));plan=orchestration["plan"]
                problem=next((p for p in problems if p["id"]==plan["problem_id"]),None)
                Turn = m.LearningTurn
                backfill = db.scalar(select(Turn.id).where(
                    Turn.project_id == t.project_id, Turn.status == "completed",
                    tuple_(Turn.created_at, Turn.id) > tuple_(t.created_at, t.id),
                ).limit(1)) is not None
                if problem is None:
                    problem={"id":plan["problem_id"]}
                    problems.append(problem)
                elif backfill:
                    # 旧轮补发的材料仍归原题，已保存的问题进度不回滚。
                    problem=deepcopy(problem)
                # 旧失败轮次可能在后续讨论后才重试；保留随后确认的事实和累计摘要。
                stale_memory=state.get("summary","")!=plan.get("context_summary",state.get("summary",""))
                for key in ("topic","known","unknown","stage"):
                    if plan.get("needs_clarification") or plan.get("scope")=="out_of_scope":continue
                    if not stale_memory or not problem.get(key):problem[key]=plan[key]
                if plan.get('sql_environment') and (not stale_memory or not problem.get('sql_environment')):
                    problem['sql_environment']=plan['sql_environment']
                problem["last_turn_id"]=t.id
                # 步骤属于问题骨架；讲到哪一步只由老师自述的 taught_step 记账，卡片与正文都不改进度。
                if plan.get("steps"):problem["steps"]=plan["steps"]
                if plan.get("covered"):problem["covered"]=plan["covered"]
                problem.setdefault("step_index",0)
                problem.setdefault("covered",[])
                problem["image_ids"]=list(db.scalars(select(m.LearningImage.id).where(m.LearningImage.turn_id==t.id)).all()) or problem.get("image_ids",[])
                if not backfill:
                    state.pop("pending_probe", None)
                    for result in orchestration["results"].values():
                        if result.get("_pending_probe"):
                            state["pending_probe"] = result["_pending_probe"]
                    if state.get("active_problem_id")!=plan["problem_id"]:state.pop("active_material_id",None)
                    state["active_problem_id"]=plan["problem_id"]
                    if plan.get("material_id"):state["active_material_id"]=plan["material_id"]
                if t.action=="feedback":problem["last_attempt_turn_id"]=t.id
                for agent,result in orchestration["results"].items():
                    # 讲到哪一步只认老师自述的 taught_step，且只在真正授课的轮次记账（不在骨架内的自述步骤由 progress 忽略）。
                    if result.get("taught_step") and not plan.get("needs_clarification") and plan.get("scope")!="out_of_scope":
                        progress.teach(problem,result["taught_step"])
                    saved=save_materials(db,t,result,{"creator_agent":agent,"problem_id":plan["problem_id"]})
                    for a in saved:
                        if not backfill and a.kind=="exercise":state["active_material_id"]=a.id
                summary=state.get("summary","") if plan.get("needs_clarification") or plan.get("scope")=="out_of_scope" else plan["summary"]
                if (backfill or stale_memory) and state.get("summary"):
                    current=state["summary"]
                    extra="\n旧轮补充（以后续确认为准）："+summary[:1900] if summary and summary != current else ""
                    summary=current+extra[:max(0,6000-len(current))]
                state.update({"summary":summary,"problems":problems})
                conversation.state=state
                learner_profile.record(db, conversation, t, plan, orchestration["results"])
            else:save_materials(db,t,out)
            project=db.get(m.Project,t.project_id)
            if project:project.updated_at=datetime.now(timezone.utc)
            db.commit()
    except Exception:
        logger.exception("教学轮次失败 %s",turn_id)
        with SessionLocal() as db:
            t=db.get(m.LearningTurn,turn_id)
            if t and t.status=="processing":
                t.status="error";t.error="暂时未能完成讲解，请重试。你的问题和图片已保留。";db.commit()
    finally:
        learning_stream.finish(turn_id)


def save_materials(db,t,out,metadata=None):
    saved=[]
    for key in ("example","exercise","study_card","summary"):
        value=out.get(key)
        if not value:continue
        content={"text":value};private={}
        title={"example":"学习例题","exercise":"变式练习","study_card":"分析思路卡","summary":"学习小结"}[key]
        if key=="exercise":
            content={"question":value["question"],"knowledge":value["knowledge"],"source":"AI 生成练习","revealed_hints":[],"hint_count":len(value["hints"]),"answer_revealed":False}
            private={"hints":value["hints"],"answer":value["answer"]};title=value["title"]
            if t.action == "practice" and t.text in learner_profile.REVIEW_TARGETS:
                private["review_skill"] = learner_profile.REVIEW_TARGETS[t.text]
        elif key=="study_card":content=value
        private.update(metadata or {})
        # 生成物冻结自己当时的契约，后续修改提示词或规则不重判历史材料。
        private["contract"]=contract_ref()
        material=m.LearningMaterial(project_id=t.project_id,turn_id=t.id,kind=key,title=title,content=content,private_data=private)
        db.add(material);db.flush()
        saved.append(material)
    return saved


def activate_material(db,a):
    conversation=db.scalar(select(m.LearningConversation).where(m.LearningConversation.project_id==a.project_id).with_for_update())
    if conversation:
        state=dict(conversation.state);state["active_material_id"]=a.id
        if a.private_data.get("problem_id"):state["active_problem_id"]=a.private_data["problem_id"]
        conversation.state=state


def grade_check(db,a,choice=None,dismiss=False):
    """V1.6.0 起不再新生成检查点，此函数只服务旧会话里已发布的卡片：判定只用后端缓存，不调用模型。"""
    content=dict(a.content);private=a.private_data;choices=content.get("choices",[])
    if not dismiss and not (isinstance(choice,int) and 0<=choice<len(choices)):raise ValueError("检查点选项不存在")
    conversation=db.scalar(select(m.LearningConversation).where(m.LearningConversation.project_id==a.project_id).with_for_update())
    state=deepcopy(conversation.state) if conversation else {}
    problem=next((p for p in state.get("problems",[]) if p["id"]==private.get("problem_id")),None) if conversation else None
    if content.get("status")!="pending":
        # 重复提交既不重新判定也不动进度：只按现有掌握记录读回同一个指针，幂等。
        return {"material":public_material(a),"verdict":content.get("status"),
                "step_index":progress.frontier(problem.get("steps",[]),progress.covered(problem)) if problem is not None else None}
    correct=not dismiss and choice==private.get("answer")
    if conversation and not dismiss and not content.get("attempts"):
        source = db.get(m.LearningTurn, a.turn_id) if a.turn_id else None
        skill = learner_profile.classify(content.get("step"), content.get("question"),
                                         source.topic if source else "", domain=private.get("creator_agent"))
        if skill:
            db.add(m.LearningEvidence(user_id=conversation.user_id, exercise_id=a.id,
                                      skill=skill, outcome="正确" if correct else "错误"))
    if not dismiss:content["attempts"]=[*content.get("attempts",[]),{"choice":choice,"correct":correct}]
    if correct or dismiss:content["status"]="passed" if correct else "dismissed"
    else:content["last_misread"]=private.get("misreads",[])[choice]
    a.content=content
    step_index=None
    if conversation:
        if problem is not None:
            steps=problem.get("steps",[])
            position=next((i for i,step in enumerate(steps) if progress.key(step)==progress.key(content.get("step",""))),None)
            if correct or dismiss:
                problem["checks"]=[*problem.get("checks",[]),{"material_id":a.id,"step":content.get("step"),"result":content["status"],"attempts":len(content.get("attempts",[]))}][-8:]
            # 答对即该步已掌握，与卡片是不是进度指针那一步无关；跳过只结束卡片，不记掌握。
            if correct and position is not None:problem.setdefault("mastered",[]).append(steps[position])
            # 指针落在第一个尚未掌握的步骤：提前答对后面步骤时中间缺口仍待补，补齐后自动前进。
            step_index=progress.apply(problem)
            conversation.state=state
    return {"material":public_material(a),"verdict":"passed" if correct else "dismissed" if dismiss else "wrong","step_index":step_index}
