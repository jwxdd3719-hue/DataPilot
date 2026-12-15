"""讲透做完再给题末例题：进度按 taught_step 记账，例题条件不满足只丢例题，旧检查点仍可判定。"""
import json
from copy import deepcopy

import pytest
from sqlalchemy import select

from app.agents import teaching_policy as policy
from app.agents.llm import StubClient
from app.config import settings
from app.db import models as m
from app.db.base import SessionLocal
from tests.test_conversation import scene, send, wait

STEPS = ["读题面", "写筛选", "处理缺失", "检查输出"]
EXAMPLE = "另一张成绩表 score(班级, 分数)，写出不含缺失分的班级条数。这道题可做可不做。"
EXERCISE = {"title": "缺失值练习", "question": "写出不含缺失行的成绩条数。", "knowledge": "缺失值筛选",
            "hints": ["先确定缺失怎么表示。"], "answer": "完整参考解法：用 !is.na(score) 过滤后再用 nrow 计数。"}
ARTIFACT = "先算缺失数再过滤：\n\n```r\nclean_scores <- function(df) {\n  keep <- !is.na(df$score)\n  df[keep, , drop = FALSE]\n}\n```\n"
OMIT = object()


@pytest.fixture
def stepper(scene, monkeypatch):
    """按脚本给每轮讲到的那一步与题末例题，验证后端进度与例题闸语义。"""
    h, bob, _ = scene
    seen = []
    script = {"spine": STEPS, "taught": STEPS[0], "example": EXAMPLE, "new": True,
              "exercise": False, "fail": False, "reply": "缺失值用 NA 表示，筛选时先判断哪些行是真的缺失。"}

    def chat(self, messages):
        seen.append(messages)
        system = messages[0]["content"]
        if "AGENT:single" in system and "primary_domain" not in system:
            return json.dumps({"topic": "缺失值统计", "jobs": [{"agent": "r", "task": "讲解缺失值筛选"}],
                               "new_problem": script["new"], "steps": script["spine"], "known": ["每行一名学生"],
                               "unknown": [], "summary": "已讨论缺失值筛选"}, ensure_ascii=False)
        if script["fail"] and "primary_domain" in system:
            raise RuntimeError("网络中断")
        out = {"primary_domain": "r", "mode": "code_tutor", "topic": "缺失值", "reply": script["reply"]}
        if script["taught"] is not OMIT:
            out["taught_step"] = script["taught"]
        if script["example"] is not OMIT:
            out["example"] = script["example"]
        if script["exercise"]:
            out["exercise"] = EXERCISE
        return json.dumps(out, ensure_ascii=False)

    monkeypatch.setattr(StubClient, "chat", chat)
    return h, bob, seen, script


def turn(client, h, script, text, **extra):
    script["new"] = extra.pop("new", script["new"])
    assert send(client, h, text, architecture="single", **extra).status_code == 202
    return wait(client, h)


def of_kind(state, kind):
    return [a for a in state["materials"] if a["kind"] == kind]


def problem(state):
    return next(p for p in state["state"]["problems"] if p["id"] == state["state"]["active_problem_id"])


def progress_of(client, h):
    return problem(client.get("/api/learning/conversation", headers=h).json())


def teach_calls(seen):
    return len([messages for messages in seen if "primary_domain" in messages[0]["content"]])


def prepared(seen):
    return len([m for m in seen if "AGENT:single" in m[0]["content"] and "primary_domain" not in m[0]["content"]])


@pytest.fixture
def audit(tmp_path, monkeypatch):
    """把后端校验事件引到 tmp_path，丢例题的原因必须留档。"""
    monkeypatch.setattr(settings, "storage_dir", tmp_path)
    monkeypatch.setattr(settings, "cache_metrics_enabled", True)
    return tmp_path


def dropped(audit):
    path = audit / "metrics" / "cache.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    return [row for row in rows if row["event"] == "example_dropped"]


def test_example_ships_as_plain_text_and_no_checkpoint_card_exists(client, stepper):
    """例题就是文字：没有选项、判定状态与卡片字段，V1.6 起也不再新生成检查点。"""
    h, _, seen, script = stepper
    script["taught"] = STEPS[-1]
    state = turn(client, h, script, "R 里 NA 怎么处理")
    example = of_kind(state, "example")[0]
    assert example["content"] == {"text": EXAMPLE}
    assert example["creator_agent"] == "r" and example["problem_id"] == problem(state)["id"]
    assert of_kind(state, "check") == []
    assert "choices" not in json.dumps(state, ensure_ascii=False)
    with SessionLocal() as db:
        private = db.get(m.LearningMaterial, example["id"]).private_data
        assert set(private["contract"]) == {"v", "fp"} and private["contract"]["v"] == 3


def test_taught_step_marks_coverage_and_moves_the_pointer(client, stepper):
    """讲到哪一步由后端按 taught_step 记账；模型自述的“已完成”不算。"""
    h, _, seen, script = stepper
    script["example"] = OMIT
    state = turn(client, h, script, "R 里 NA 怎么处理")
    logged = problem(state)
    assert logged["covered"] == [STEPS[0]] and logged["step_index"] == 1 and logged["stage"] == STEPS[1]
    script["taught"] = STEPS[2]
    state = turn(client, h, script, "这一步之后直接讲缺失值处理", new=False)
    logged = problem(state)
    # 一路讲到第三步：前面两步也算讲到，指针跟到最后一步之后。
    assert logged["covered"] == STEPS[:3] and logged["step_index"] == 3 and logged["stage"] == STEPS[3]
    assert of_kind(state, "check") == []


def test_untaught_self_claim_and_missing_taught_step_leave_progress_untouched(client, stepper):
    """不在骨架里的自述步骤不改进度；本轮没声明讲到哪一步时，例题一样被挡在门外。"""
    h, _, seen, script = stepper
    script["taught"] = "随便说的一步"
    state = turn(client, h, script, "R 里 NA 怎么处理")
    logged = progress_of(client, h)
    assert logged["covered"] == [] and logged["step_index"] == 0 and of_kind(state, "example") == []
    script["taught"] = OMIT
    script["spine"] = []
    state = turn(client, h, script, "讲讲概念就行", new=False)
    assert state["turns"][-1]["status"] == "completed"
    logged = problem(state)
    # 骨架属于问题，不会因为某轮没重述就丢掉；骨架还在就没有抢跑的例题。
    assert logged["steps"] == STEPS and logged["covered"] == [] and logged["step_index"] == 0
    assert of_kind(state, "example") == []


def test_example_gate_needs_the_whole_spine_taught():
    rules = policy.contract("讲缺失值", domain="r", steps=STEPS, covered=[STEPS[0]])
    lesson = {"reply": "缺失值用 NA 表示，筛选时先判断哪些行是真的缺失。", "topic": "缺失值",
              "taught_step": STEPS[1], "example": EXAMPLE}
    assert policy.violation(lesson, rules) == policy.EXAMPLE_EARLY + " / ".join(STEPS[2:])
    lesson["taught_step"] = STEPS[-1]
    assert policy.violation(lesson, rules) is None
    lesson["taught_step"] = "凭空的一步"
    assert policy.violation(lesson, rules).startswith(policy.STEP_LIST)
    lesson["example"] = None
    assert policy.violation(lesson, rules) is None, "不给例题时 taught_step 不卡讲解"


def test_example_gate_without_a_spine_needs_a_finished_deliverable():
    lesson = {"reply": "先想清楚要返回什么，再写过滤。", "topic": "缺失值", "example": EXAMPLE}
    assert policy.violation(lesson, policy.contract("给我完整函数", domain="r")) == policy.EXAMPLE_NO_ARTIFACT
    assert policy.violation(dict(lesson, reply=ARTIFACT), policy.contract("给我完整函数", domain="r")) is None
    # 没要求交付代码的闲聊轮不设这道闸。
    assert policy.violation(lesson, policy.contract("NA 是什么意思", domain="r")) is None


def test_length_ceiling_follows_the_turn_contract():
    assert policy.contract("给我完整的可提交查询", domain="sql")["max_chars"] == 20000
    assert policy.contract("详细讲解这一步", domain="r")["max_chars"] == 6000
    assert policy.contract("NA 怎么理解", domain="r")["max_chars"] == 3600
    assert policy.contract("简短说一句", domain="r")["max_chars"] == 600


def test_only_a_broken_example_may_be_dropped_not_a_broken_lesson():
    """丢例题只服务例题自身的错，讲解本身不合格仍是整轮失败（不能被降级掩盖）。"""
    rules = policy.contract("讲缺失值", domain="r", steps=STEPS)
    early = {"reply": "缺失值用 NA 表示，筛选时先判断哪些行是真的缺失。", "topic": "缺失值",
             "taught_step": STEPS[0], "example": EXAMPLE}
    assert policy.example_only(policy.violation(early, rules))
    rambling = dict(early, taught_step=STEPS[-1], reply="缺失值用 NA 表示。" * 1200)
    assert policy.violation(rambling, rules) and not policy.example_only(policy.violation(rambling, rules))
    announced = dict(early, taught_step=STEPS[-1], reply="下面是一道例题，做不做都行。", exercise=EXERCISE)
    assert not policy.example_only(policy.violation(announced, rules)), "先讲后练是讲解闸，不能靠丢例题糊过去"


def test_early_example_is_dropped_after_a_correction_and_the_lesson_survives(client, stepper, audit):
    """例题抢跑：先给一次纠正机会，仍不满足就丢例题留讲解，讲解本身照常交付。"""
    h, _, seen, script = stepper
    state = turn(client, h, script, "R 里 NA 怎么处理")
    assert state["turns"][-1]["status"] == "completed" and of_kind(state, "example") == []
    assert state["turns"][-1]["reply"]
    assert teach_calls(seen) == 3, "例题条件可以先纠正，纠正不成才降级丢例题"
    assert "题末例题" not in str(seen[-1][-1]) and "全部讲到" in str(seen[-1][-1])
    assert len(dropped(audit)) == 1 and "还没有全部讲到" in dropped(audit)[0]["detail"]
    assert progress_of(client, h)["step_index"] == 1


def test_completed_turn_ships_the_example_after_the_lesson(client, stepper, audit):
    h, _, seen, script = stepper
    script["taught"] = STEPS[-1]
    state = turn(client, h, script, "R 里 NA 怎么处理")
    assert state["turns"][-1]["status"] == "completed" and len(of_kind(state, "example")) == 1
    assert dropped(audit) == [] and progress_of(client, h)["step_index"] == len(STEPS)


def test_no_example_when_student_refuses_materials_or_asks_clarification(client, stepper):
    h, _, seen, script = stepper
    script["taught"] = STEPS[-1]
    seen_before = len(seen)
    assert send(client, h, "只讲概念，不生成材料", architecture="single").status_code == 202
    state = wait(client, h)
    assert state["turns"][-1]["status"] == "completed" and of_kind(state, "example") == []
    assert len(seen) > seen_before


def test_retry_replays_recorded_slots_and_keeps_student_state(client, stepper):
    """重试只补跑失败的那一步：已展开的提示与参考答案不重新发布，讲到的进度也不回退。"""
    h, _, seen, script = stepper
    script["taught"] = STEPS[-1]
    script["exercise"] = True
    state = turn(client, h, script, "R 里 NA 怎么处理")
    first_turn = state["turns"][0]["id"]
    example = next(a for a in of_kind(state, "example") if a["turn_id"] == first_turn)
    exercise = next(a for a in state["materials"] if a["kind"] == "exercise" and a["turn_id"] == first_turn)
    calls = len(seen)
    client.post(f"/api/learning/materials/{exercise['id']}/hint", headers=h)
    client.post(f"/api/learning/materials/{exercise['id']}/answer", headers=h)
    assert len(seen) == calls, "提示与答案只读缓存，不该再发模型请求"

    script["fail"] = True
    failed = turn(client, h, script, "再讲一遍缺失值", new=False)
    assert failed["turns"][-1]["status"] == "error"
    before = prepared(seen)
    script["fail"] = False
    assert client.post(f"/api/learning/turns/{failed['turns'][-1]['id']}/retry", headers=h).status_code == 202
    state = wait(client, h)
    assert state["turns"][-1]["status"] == "completed" and prepared(seen) == before

    shipped = [a for a in state["materials"] if a["turn_id"] == first_turn]
    examples = [a for a in shipped if a["kind"] == "example"]
    assert len(examples) == 1 and examples[0]["id"] == example["id"]
    kept = next(a for a in shipped if a["kind"] == "exercise")["content"]
    assert kept["answer_revealed"] and len(kept["revealed_hints"]) == 1
    assert progress_of(client, h)["step_index"] == len(STEPS)


def test_legacy_checkpoint_still_grades_and_never_ships_again(client, stepper):
    """旧会话已发布的检查点仍可判定且不重发；新轮次只出讲解与例题。"""
    h, _, seen, script = stepper
    state = turn(client, h, script, "R 里 NA 怎么处理")
    turn_id = state["turns"][0]["id"]
    with SessionLocal() as db:
        t = db.get(m.LearningTurn, turn_id)
        card = m.LearningMaterial(project_id=t.project_id, turn_id=t.id, kind="check", title="检查点 · 写筛选",
                                  content={"question": "哪种写法筛非缺失行？", "choices": ["!is.na(x)", "is.na(x)"],
                                           "step": STEPS[1], "status": "pending", "attempts": []},
                                  private_data={"answer": 0, "misreads": ["留下的是缺失行", "两项相同"],
                                                "problem_id": problem(state)["id"], "creator_agent": "r"})
        db.add(card)
        db.get(m.LearningConversation, state["id"]).state = {**state["state"], "problems": [
            {**problem(state), "covered": [STEPS[0]], "step_index": 1}]}
        db.commit()
        card_id = card.id
    before = len(seen)
    out = client.post(f"/api/learning/materials/{card_id}/check", headers=h, json={"choice": 0}).json()
    assert out["verdict"] == "passed" and out["step_index"] == 2 and len(seen) == before
    logged = progress_of(client, h)
    assert logged["step_index"] == 2 and [c["result"] for c in logged["checks"]] == ["passed"]
    script["taught"] = STEPS[1]
    script["example"] = OMIT
    state = turn(client, h, script, "接着讲筛选", new=False)
    new_turn = state["turns"][-1]["id"]
    assert [a for a in of_kind(state, "check") if a["turn_id"] == new_turn] == [], "检查点通道已关，旧卡片判定完不会再发新的"
    assert of_kind(state, "example") == []


def test_pre_v16_progress_reads_back_covered_steps(client, stepper):
    """旧会话只有 step_index 与检查点掌握记录：一起读回成讲到记录，之后照样前进。"""
    h, _, seen, script = stepper
    state = turn(client, h, script, "R 里 NA 怎么处理")
    with SessionLocal() as db:
        frozen = deepcopy(db.get(m.LearningConversation, state["id"]).state)
        for item in frozen["problems"]:
            item.pop("covered", None)
            item["mastered"] = [STEPS[0], STEPS[2]]
            item["step_index"] = 1
        db.get(m.LearningConversation, state["id"]).state = frozen
        db.commit()
    logged = progress_of(client, h)
    assert logged["step_index"] == 1 and "covered" not in logged, "读取旧进度时不顺手改写存储"
    script["taught"] = STEPS[1]
    script["example"] = OMIT
    turn(client, h, script, "回头补第二步", new=False)
    logged = progress_of(client, h)
    assert logged["covered"] == STEPS[:3]
    assert logged["step_index"] == 3 and logged["mastered"] == [STEPS[0], STEPS[2]]
