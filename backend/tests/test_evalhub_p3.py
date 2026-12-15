"""P3 确定性回放：把 2026-11-22 真实批的模型应答搬回离线管线，0 请求 0 花费。

录音里 accepted 应答 = 后端当时**校验通过的模型输出**（`learning_agent_calls.result` 逐字段，
剥掉后端自己补的 _sources/_retrievals/_modules）；被拒尝试 = 按归档的拒绝理由重建，
构建时真的跑一遍后端校验、确认拒绝理由与归档逐字相等（`scripts/evalhub_recordings.py`）。

**这份语料录于 v1 契约（检查点时代），V1.6.0 把那条通道关了。**于是回放能证明的东西窄了一截：
剩下的只有讲解正文、步骤骨架、篇幅与交付通道——`check` 字段在今天的 `UnifiedReply` 里根本不存在，
卡片不再产出，它的判定结论与那 7 次 check 校验拒绝也复现不出来。这里逐格把这件事断言出来，
不拿"卡片数对不上"当产品回归（重建语料要一次真实 v3 批，记在 V1.6.1）。

provider 侧三项（契约指纹、档位参数、用量）在回放里永远是 na——回放一次请求都不发，
`llm_mode` 本身在指纹里。谁要是想拿回放冒充档位保真证据，`contract_stable` 会先给出 na。

修复前的进度缺陷（卡片判对、指针冻结）不靠回放证明：那是归档观测，由
`test_pre_fix_freeze_stays_in_the_archive` 逐字段钉住；修复后的进度语义由
`tests/test_examples_v160.py`（讲到集合按 taught_step 记账）负责。
"""
from __future__ import annotations

import json
import re

import pytest
from sqlalchemy import select

from app.agents import single as single_agent
from app.config import settings
from evalhub import checks, recordings, registry, runner, store

SUITE = "frontier-retest"
OFF = "frontier-retest__r-missing-mean__off__r1"
HIGH = "frontier-retest__r-missing-mean__high__r1"
LOW = "frontier-retest__r-group-mean__low__r1"
REJECTED = "frontier-retest__sql-group-having__low__r1"
CONTROL = "frontier-retest__r-granularity__off__r1"
CORPUS = dict(recordings=18, round_trips=43, rejected_attempts=7, replayed_cards=17)
GATE = dict(card_retired=17, no_card=1)


@pytest.fixture(scope="module")
def hub_db():
    store.reset_engine()
    store.init_db()
    yield store.session
    store.drop_db()
    store.reset_engine()


@pytest.fixture(scope="module")
def reg():
    return registry.load()


@pytest.fixture(autouse=True)
def batch_env(monkeypatch):
    """照 frontier-retest 的 requires 摆环境；LLM_MODE 由 conftest 定死为 stub。"""
    monkeypatch.setattr(settings, "teaching_mode", True)
    monkeypatch.setattr(settings, "agent_architecture", "single")
    monkeypatch.setattr(settings, "llm_mode", "stub")


def _run(reg, hub_db, tmp_path, tag="ev", **filters) -> tuple[runner.Harness, runner.Plan]:
    with hub_db() as session:
        plan = runner.make_plan(reg, SUITE, session, evidence_dir=tmp_path / tag, **filters)
        harness = runner.Harness(plan, reg, poll=0.01, timeout=180, replay=True)
        harness.execute(session)
    return harness, plan


def _one(reg, hub_db, tmp_path, *, case: str, variant: str) -> dict:
    harness, plan = _run(reg, hub_db, tmp_path, tag=f"ev-{case}-{variant}", cases=[case], variants=[variant])
    assert plan.preflight and len(harness.rows) == 1, harness.stop_reason
    return harness.rows[0]


def _verdicts(row: dict) -> dict:
    return {kind: (met, note) for kind, met, _, note in checks.derive(row, {"expects": row["expects"]})}


def _teach_attempts(recording: dict) -> list[dict]:
    return next(call["attempts"] for call in recording["calls"] if call["slot"] == "single_teach")


# ---------------- 一、语料本身：静态体检与来源边界 ----------------

def test_recordings_corpus_is_clean_and_complete(reg):
    issues, summary = recordings.check_all(reg)
    assert issues == []
    assert {key: summary[key] for key in CORPUS} == CORPUS
    assert summary["suite"] == {SUITE: CORPUS["recordings"]}


HEX_DIGITS = re.compile(r"\b[0-9a-f]{16,}\b", re.I)
UUID = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.I)


def _human_text(blob: str) -> str:
    """只留下人会读的字符：内容指纹和运行期 UUID 是十六进制串，里面必然长出 11 位纯数字段，不该算进 PII 筛查。"""
    return HEX_DIGITS.sub("", UUID.sub("", blob))


def test_recordings_only_carry_synthetic_registry_text(reg):
    for rid in recordings.list_ids():
        recording = recordings.load(rid)
        case = reg.cases[recording["case"]]
        assert case["provenance"] == "synthetic", rid
        assert recording["student_text"] == case["text"], rid
        blob = _human_text(json.dumps(recording, ensure_ascii=False))
        assert "@" not in blob, f"{rid} 里出现了邮箱形状的内容"
        assert not re.search(r"\d{11}", blob), f"{rid} 里出现了手机号形状的内容"


def test_every_recording_declares_what_cannot_be_reproduced():
    for rid in recordings.list_ids():
        recording = recordings.load(rid)
        assert recording["fidelity"] == "stored_call_result", rid
        provenance = recording["provenance"]
        assert provenance["raw_bytes_archived"] is False, rid
        gaps = " ".join(provenance["declared_gaps"])
        assert "provider 原始字符串" in gaps and "na" in gaps, rid
        assert "被拒尝试" in " ".join(provenance["unreproducible"]), rid


def test_accepted_payloads_are_the_validated_model_output_not_handwritten():
    """accepted 应答必须过它当初通过的 Schema；语料里的交付物全是 v1 的 check，没有一条 v3 例题。"""
    from app.agents.orchestrator import Plan
    from app.agents.single import UnifiedReply

    checked = cards = examples = 0
    for rid in recordings.list_ids():
        for call in recordings.load(rid)["calls"]:
            entry = call["attempts"][-1]
            assert entry["outcome"] == "accepted" and entry["provenance"] == "stored_call_result", rid
            payload = entry["payload"]
            assert not [key for key in payload if key.startswith("_")], f"{rid} 没剥掉后端补的观测键"
            if call["slot"] == "single_prepare":
                assert Plan.model_validate(payload).jobs, rid
            else:
                # v3 的 UnifiedReply 连 check 这一栏都没有：归档卡"过"今天的 Schema，是因为它根本不被读。
                assert "check" not in UnifiedReply.model_fields and "taught_step" in UnifiedReply.model_fields
                reply = UnifiedReply.model_validate(payload)
                assert reply.taught_step is None, rid
                cards += bool(payload.get("check"))
                examples += bool(payload.get("example"))
            checked += 1
    assert checked == CORPUS["recordings"] * 2
    assert (cards, examples) == (17, 0), "语料里的结构化交付物只有检查点卡：v3 的题末例题在这份归档里不存在"


# ---------------- 二、回放客户端：只认录音，不猜答案 ----------------

def test_replay_client_serves_attempts_in_order_and_then_refuses():
    recording = recordings.load(LOW)
    teach = next(call for call in recording["calls"] if call["slot"] == "single_teach")
    assert [entry["outcome"] for entry in teach["attempts"]] == ["rejected", "accepted"]
    client = recordings.ReplayClient(recording)
    prompts = {"single_prepare": [{"role": "system", "content": "本步只返回Plan JSON"}],
               "single_teach": [{"role": "system", "content": "标识AGENT:single"}]}
    broken = json.loads(client.chat(prompts["single_teach"]))
    assert len(broken["check"]["misreads"]) == len(broken["check"]["choices"]) - 1
    assert client.calls == 1
    accepted = json.loads(client.chat(prompts["single_teach"]))
    assert accepted == teach["attempts"][-1]["payload"]
    assert json.loads(client.chat(prompts["single_prepare"]))["jobs"][0]["agent"] == recording["domain"]
    assert client.unused == {}
    with pytest.raises(recordings.ReplayExhausted):
        client.chat(prompts["single_teach"])


def test_replay_client_refuses_unknown_slots_and_structured_calls():
    client = recordings.ReplayClient(recordings.load(CONTROL))
    with pytest.raises(recordings.ReplayUnknownSlot):
        client.chat([{"role": "system", "content": "本轮没有任何已知槽位标记"}])
    with pytest.raises(recordings.ReplayUnknownSlot):
        client.structured("prompt", None, node="qr")
    with pytest.raises(recordings.ReplayMissing):
        recordings.load("frontier-retest__no-such-case__off__r1")


# ---------------- 三、契约换了代：语料与今天的闸 ----------------

def test_gate_status_declares_the_corpus_split(reg):
    """17 格只剩讲解（检查点通道已关），1 格本来没交付物；今天没有一格需要补一次纠正往返。"""
    split = recordings.gate_summary()
    assert {key: len(value) for key, value in split.items()} == GATE
    assert split.get(recordings.GATE_CORRECTION, []) == []
    assert split[recordings.GATE_CHANNEL_CLOSED]
    for rid in split[recordings.GATE_CHANNEL_CLOSED]:
        status, why = recordings.gate_status(recordings.load(rid))
        assert status == recordings.GATE_CHANNEL_CLOSED and "通道已关" in why, rid
        assert recordings.accepted_teach(recordings.load(rid)).get("check"), rid
    for rid in split[recordings.GATE_NO_CARD]:
        payload = recordings.accepted_teach(recordings.load(rid))
        assert not (payload.get("check") or payload.get("example")), rid


def test_pre_fix_freeze_stays_in_the_archive(reg):
    """修复前的缺陷观测原样留在录音里：卡片考第 2 步、判定 passed、指针停在第 1 步。"""
    observed = recordings.load(HIGH)["observed"]
    card = observed["cards"][0]
    assert card["step_in_steps"] == 1 and card["frontier_before"] == 0 and card["is_frontier"] is False
    assert card["verdict"] == "passed" and card["step_index_after"] == 0
    bound = [item for rid in recordings.list_ids() for item in recordings.load(rid)["observed"]["cards"]
             if item["step_in_steps"] is not None]
    assert len(bound) == 14 and sum(1 for item in bound if not item["is_frontier"]) == 7


def test_replay_batch_owns_its_channel_end_to_end(reg, hub_db, tmp_path):
    """回放通道归批次自己装与拆：测试不预先打补丁也回放得起来，跑完不许把补丁漏给下一个批。

    CLI 的 `run --replay` 走的就是这条无人辅助的路径——早先只有测试模块自己打了补丁，
    命令行于是静默掉回 StubClient 默认应答，还照样盖上 replay 戳。
    """
    from app.agents.llm import StubClient

    before_chat, before_retrieve = StubClient.chat, single_agent.retrieve
    assert recordings.current() is None
    row = _one(reg, hub_db, tmp_path, case="r-granularity", variant="off")
    assert (StubClient.chat, single_agent.retrieve) == (before_chat, before_retrieve), "批次结束后通道没还原"
    assert recordings.current() is None
    assert row["provider_calls"] == 0 and row["llm_mode"] == "stub"
    # 拿到的是录音而不是 stub 默认应答：讲解正文长度与归档真实批逐字同级。
    assert row["diagnostics"]["reply_chars"] == recordings.load(CONTROL)["observed"]["reply_chars"]
    assert row["contract_v"] == 3 and row["taught_step"] is None and row["graded"] == []


def test_v1_checkpoint_expectations_are_na_not_failed(reg, hub_db, tmp_path):
    """契约换了代，旧期望不再判新旧证据：card_delivered/anchored/progress_delta 一律 na 并写明原因。"""
    row = _one(reg, hub_db, tmp_path, case="r-granularity", variant="off")
    verdicts = _verdicts(row)
    assert verdicts["card_delivered"][0] is None and "v3" in verdicts["card_delivered"][1], verdicts
    assert "anchored" not in verdicts and "progress_delta" not in verdicts, "检查点时代的两项不该在 v3 行里出现"
    assert verdicts["spine_present"][0] is True and verdicts["covered_delta"][0] is True
    assert "example_present" not in verdicts, "用例没声明要题末例题，就不该凭空冒出一道期望"
    assert verdicts["example_gated"][0] is None and "没发题末例题" in verdicts["example_gated"][1]


def test_empty_spine_lesson_survives_without_a_dropped_card(reg, hub_db, tmp_path):
    """骨架为空的 v1 卡片今天已不存在可丢：讲解照旧交付，讲到集合判 na（D-V1.5.1-03 的前半段仍成立）。"""
    row = _one(reg, hub_db, tmp_path, case="r-missing-mean", variant="off")
    observed = recordings.load(OFF)["observed"]
    assert row["steps"] == [] == observed["steps"] and row["status"] == "completed"
    assert row["graded"] == [] and row["checkpoint_dropped"] is False and row["example_dropped"] is False
    assert row["diagnostics"]["reply_chars"] == observed["reply_chars"], "通道关的是卡片，不是讲解"
    verdicts = _verdicts(row)
    assert verdicts["spine_present"][0] is False and verdicts["covered_delta"][0] is None
    assert "没有步骤骨架" in verdicts["covered_delta"][1]
    assert verdicts["within_budget"][0] is True


def test_rejected_attempts_differ_from_the_final_answer_only_in_the_check_field():
    """7 条重建的被拒尝试与终稿正文逐字相同、只差 v1 的 check 一栏——这正是 v3 回放还能复现归档正文的原因。"""
    seen = 0
    for rid in recordings.list_ids():
        attempts = _teach_attempts(recordings.load(rid))
        if len(attempts) == 1:
            continue
        draft, final = attempts[0]["payload"], attempts[-1]["payload"]
        assert draft["reply"] == final["reply"], rid
        assert [key for key in set(draft) | set(final) if draft.get(key) != final.get(key)] == ["check"], rid
        seen += 1
    assert seen == CORPUS["rejected_attempts"]


def test_archived_check_rejection_is_not_reproduced_as_a_product_fact(reg, hub_db, tmp_path):
    """v1 那 7 次 check 校验拒绝在 v3 里不会发生：少的是卡片与那一次重试，不是这一轮的讲解。

    v3 的 `UnifiedReply` 没有 `check` 这一栏，misreads 数量的旧校验无从存在，于是归档的第一份草稿
    直接过闸——交付正文与真实批终稿逐字相同。谁把语料重建到 v3，必须同时改掉这里：
    "这批 0 次拒绝事件"说的是契约换了代，不是校验变严了或变松了。
    """
    row = _one(reg, hub_db, tmp_path, case="sql-group-having", variant="low")
    recording = recordings.load(REJECTED)
    observed = recording["observed"]
    assert len(observed["rejections"]) == 1 and observed["rejections"][0]["detail"].endswith(
        "choices 与 misreads 数量必须一致")
    assert row["rejected"] == [] and row["checkpoint_dropped"] is False and row["graded"] == []
    assert row["diagnostics"]["reply_chars"] == observed["reply_chars"]
    assert _verdicts(row)["schema_clean"][0] is True


# ---------------- 四、整批复放与闸门 ----------------

def test_whole_retest_batch_replays_at_zero_cost(hub_db, reg, tmp_path):
    """整批 0 请求 0 花费；每格都能对上归档里还留下来的那几项产品事实，卡片一栏按声明归零。"""
    harness, plan = _run(reg, hub_db, tmp_path, tag="ev-all")
    assert plan.planned_turns == len(harness.rows) == CORPUS["recordings"]
    with hub_db() as db:
        run = db.scalars(select(store.EvalRun).where(store.EvalRun.suite == SUITE)
                         .order_by(store.EvalRun.started_at.desc())).first()
        assert run.notes["replay"] is True and run.notes["preflight"] is True
        assert run.spend_usd_offpeak == 0.0 and run.spend_usd_peak == 0.0
        assert db.scalars(select(store.EvalRunItem).where(store.EvalRunItem.run_id == run.id,
                                                          store.EvalRunItem.failure_class.isnot(None)
                                                          )).first() is None, "v3 下这批不该再有 infra 格"
    by_id = {recordings.recording_id(SUITE, row["case"], row["tier"], row["round"]): row for row in harness.rows}
    assert len(by_id) == CORPUS["recordings"]
    diverged = []
    for rid, row in by_id.items():
        observed = recordings.load(rid)["observed"]
        if row["provider_calls"] or [event for event in (row.get("metrics") or []) if event.get("layer") == "provider"]:
            diverged.append((rid, "回放里出现了真实请求"))
        if row["status"] != observed["status"]:
            diverged.append((rid, f"{row['status']} != {observed['status']}"))
        if row["graded"] or row["contract_v"] != 3:
            diverged.append((rid, "检查点通道已关：v3 回放里既没有卡片，也不该少盖契约版本"))
        if row["steps"] != observed["steps"]:
            diverged.append((rid, {"archived_steps": observed["steps"], "replayed_steps": row["steps"]}))
        if row["step_index_before"] != observed["step_index_before"] or row["step_index_after"] != 0:
            diverged.append((rid, "v1 应答不自述 taught_step，指针本轮不该动"))
        if sorted(row["diagnostics"]["material_kinds"]) != []:
            diverged.append((rid, f"v3 不产出 check 材料：{row['diagnostics']['material_kinds']}"))
        if row["diagnostics"]["reply_chars"] != observed["reply_chars"]:
            diverged.append((rid, {"archived_reply_chars": observed["reply_chars"],
                                   "replayed": row["diagnostics"]["reply_chars"]}))
    assert diverged == []
    assert harness.status == "completed" and harness.stop_reason is None, "v3 下这批没有 infra 格，该跑完"
    replayed = next(row for row in harness.rows if row["status"] == "completed")
    provider_na = [kind for kind, met, _, _ in checks.derive(replayed, {"expects": "check"})
                   if kind in ("contract_stable", "tier_params_faithful", "usage_reported") and met is not None]
    assert provider_na == [], "回放批的 provider 侧判定必须是 na，不许混进保真证据"


def test_replay_batch_refuses_real_llm_mode(hub_db, reg, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "llm_mode", "real")
    with hub_db() as session:
        plan = runner.make_plan(reg, SUITE, session, evidence_dir=tmp_path / "ev-real", cases=["r-missing-mean"])
    with pytest.raises(runner.Refused, match="不许 llm_mode=real"):
        runner.Harness(plan, reg, replay=True)


def test_missing_recording_is_refused_instead_of_faked(hub_db, reg, tmp_path):
    with hub_db() as session:
        tiers = runner.make_plan(reg, "tiers-smoke", session, evidence_dir=tmp_path / "ev-tiers",
                                 cases=["r-granularity"], variants=["off"])
        harness = runner.Harness(tiers, reg, poll=0.01, timeout=60, replay=True)
        with pytest.raises(runner.Refused, match="回放批缺录音"):
            harness.configure()


def test_cli_recordings_check(tmp_path, capsys):
    from scripts.evalhub import main

    assert main(["recordings", "check", "--out", str(tmp_path / "check.json")]) == 0
    payload = json.loads((tmp_path / "check.json").read_text(encoding="utf-8"))
    assert payload["problems"] == [] and payload["recordings"] == CORPUS["recordings"]
    assert "录音 18 条" in capsys.readouterr().out
