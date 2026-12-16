"""Run from backend with python -m scripts.eval_prober_live --live. Uses billed inference."""
import json
import sys
import time
import uuid
from contextlib import nullcontext
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.schema import CreateSchema, DropSchema

from app.config import settings
from app.db import models as m
from app.db.base import Base, SessionLocal, engine
from app.services.knowledge import seed_knowledge
from app.services.learning import drive_turn
from app.services.learner_profile import profile


CASES = {
    "basic": ("SQL 中 ORDER BY 怎么按降序排列？请用一个简短例子说明。", False),
    "left": ("我觉得 LEFT JOIN 后行数肯定和左表一样，因为左表每一行最多只会匹配一次。我的理解对吗？", True),
    "unknown": ("SQL JOIN 后行数为什么变多？我还是没懂，能先问我一个小问题看我卡在哪吗？", True),
    "stats": ("实验里 p 值等于 0.03，说明原假设成立的概率就是 3%，所以我可以这样写报告吧？", True),
    "r": ("我认为 R 里的 x == NA 能找到所有缺失值，因为 NA 和 NA 应该相等。我这样理解对吗？", True),
    "skip": ("我还是没懂 SQL JOIN 为什么行数变多。跳过诊断，直接讲解一个例子。", False),
    "known": ("同一个键在左表有2行，右表有3行，内连接得到6行，因为每条左记录都匹配3条。请给我一条统计右表重复键的 SQL。", False),
    "clean": ("6行。左表两条记录各自能匹配右表的三条，所以是2乘3。", False),
    "repeat": ("6行。左表两条记录各自能匹配右表的三条，所以是2乘3。", True),
}


def setup(case):
    with SessionLocal() as db:
        u = m.User(email=case+"@example.invalid", password_hash="disabled")
        db.add(u)
        db.flush()
        p = m.Project(user_id=u.id, name=case)
        db.add(p)
        db.flush()
        c = m.LearningConversation(project_id=p.id, user_id=u.id)
        db.add(c)
        mid = None
        if case in ("clean", "repeat"):
            problem = str(uuid.uuid4())
            for i in range(3 if case == "repeat" else 1):
                t = m.LearningTurn(project_id=p.id, client_id=str(i), text="来道 SQL 表连接练习",
                                   action="practice", status="completed", reply="请回答练习。")
                db.add(t)
                db.flush()
                a = m.LearningMaterial(project_id=p.id, turn_id=t.id, kind="exercise", title="SQL 表连接",
                    content=dict(question="同一键在左右表各出现2次和3次，仅按此键内连接得几行？",
                                 knowledge="SQL 表连接", revealed_hints=[], answer_revealed=False),
                    private_data=dict(problem_id=problem, creator_agent="sql", answer="2乘3等于6行。"))
                db.add(a)
                db.flush()
                mid = a.id
                if i < 2 and case == "repeat":
                    db.add(m.LearningEvidence(user_id=u.id, exercise_id=a.id, skill="SQL 表连接",
                                              cause="概念混淆", outcome="错误"))
            c.state = dict(active_problem_id=problem, active_material_id=mid,
                           problems=[dict(id=problem, topic="SQL 表连接", steps=[], covered=[])])
        db.commit()
        return c.id, mid


def run_turn(case, cid, mid, text, expected):
    with SessionLocal() as db:
        c = db.get(m.LearningConversation, cid)
        t = m.LearningTurn(project_id=c.project_id, client_id=case, text=text, material_id=mid,
                           action="feedback" if mid else "message")
        db.add(t)
        db.flush()
        db.add(m.LearningAgentCall(turn_id=t.id, slot="single_prepare", agent="single", task="准备"))
        db.commit()
    start = time.monotonic()
    drive_turn(t.id)
    with SessionLocal() as db:
        turn = db.get(m.LearningTurn, t.id)
        calls = {a.slot: a for a in db.scalars(select(m.LearningAgentCall).where(m.LearningAgentCall.turn_id==t.id))}
        p = calls.get("single_probe")
        teach = calls.get("single_teach")
        evidence = (teach.result.get("_diagnosis") or {}) if teach else {}
        state = db.get(m.LearningConversation, cid).state
        data = profile(db, c.user_id)
        result = dict(case=case, model=settings.llm_model, effort=settings.llm_reasoning_effort,
            text=text, expected=expected, status=turn.status, elapsed=round(time.monotonic()-start, 2),
            plan=calls["single_prepare"].result.get("diagnosis"), triggered=p is not None,
            probe=p.result if p else None, pending=bool(state.get("pending_probe")), reply=turn.reply,
            diagnostics=data["diagnostics"], skills=data["skills"],
            teacher_only="--teacher-only" in sys.argv,
            profile_source=evidence.get("source") or ("prober" if evidence else None),
            correction=teach.result.get("correction") if teach else None,
            calls={k:[v.duration_ms,v.llm_calls,v.input_tokens,v.output_tokens] for k,v in calls.items()})
        print(case, turn.status, result["plan"], result["triggered"], result["probe"], result["elapsed"], flush=True)
        return result


def run(case):
    cid, mid = setup(case)
    result = run_turn(case, cid, mid, *CASES[case])
    rows = [result]
    if case == "unknown" and result["pending"]:
        rows.append(run_turn("followup", cid, None, "我觉得每一行最多只能匹配一次，所以右表有多行也不会多出来。", True))
    return rows


if __name__ == "__main__":
    if sys.argv[1:2] != ["--live"] or settings.llm_mode != "real":
        raise SystemExit("Requires explicit --live and real model settings")
    teacher_only = "--teacher-only" in sys.argv
    cases = [arg for arg in sys.argv[2:] if arg != "--teacher-only"] or list(CASES)
    assert set(cases) <= CASES.keys()
    schema = "probe_eval_" + uuid.uuid4().hex
    out = Path("storage") / (schema + ".jsonl")
    out.parent.mkdir(exist_ok=True)
    print(out, flush=True)
    isolated = engine.execution_options(schema_translate_map={None: schema})
    SessionLocal.configure(bind=isolated)
    with engine.begin() as conn:
        conn.execute(CreateSchema(schema))
    try:
        Base.metadata.create_all(isolated)
        with SessionLocal() as db:
            seed_knowledge(db)
            db.commit()
        # 单独模拟路由漏触发，验证真实主模型能否在讲解后补记。此组不计入触发率。
        guard = patch("app.agents.prober.diagnose", return_value={}) if teacher_only else nullcontext()
        with guard, out.open("x", encoding="utf-8") as f, ThreadPoolExecutor(max_workers=3) as pool:
            for rows in pool.map(run, cases):
                for row in rows:
                    print(json.dumps(row, default=str, ensure_ascii=False), file=f, flush=True)
    finally:
        with engine.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
