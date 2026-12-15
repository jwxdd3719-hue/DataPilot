"""P1 跑批执行器：先给花费区间和拒绝理由，再动手；两类失败分家；证据与指标分母各管各的。

执行类测试在 `llm_mode=stub` 下跑（预演），0 次 provider 请求、0 花费。
第五节例外：它把 `RealClient` 的构造接到假传输上，走真实模式的完整代码路径（用量统计、provider 事件、
校验重试、预算闸都是真代码），但一次真实请求也不发——教学质量证据仍只认真实批，这里对的是跑批侧的账与闸。
真实跑批只在人批准 dry-run 之后发生，不放进自动化测试。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.config import settings
from evalhub import checks, legacy, registry, report, runner, spend, store
from evalhub.models import EvalCheck, EvalRunItem, EvalRun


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


STUB_STEPS = ["先确认一行代表什么", "再固定分组并选聚合列", "最后核对参与计算的行数"]
STUB_REPLY = "先确认一行代表什么：粒度决定后面分组和聚合的对象，没定粒度直接聚合，各组计数会对不上真实行数。"


@pytest.fixture(scope="module", autouse=True)
def stub_llm():
    """预演用的固定应答：照后端给定的步骤与约束回话，只证明跑批管线，不作为教学质量证据。

    StubClient 自带的 single 架构应答没有 Plan/Teach 两条 JSON，产品侧校验会直接拒掉，
    所以这里按 app 测试的既有做法替换 chat（见 tests/test_single_v135.py:13-27）。
    """
    from app.agents.llm import StubClient

    original = StubClient.chat

    def chat(self, messages):
        system = str(messages[0]["content"])
        if "AGENT:single" not in system:
            return original(self, messages)
        blob = "\n".join(str(item.get("content", "")) for item in messages)
        student = str([item["content"] for item in messages if item.get("role") == "user"][-1])
        if "primary_domain" not in system:  # 规划那一步：只回 Plan
            domain = "sql" if re.search(r"SQL|SELECT|GROUP\s+BY|WHERE", student, re.I) else "r"
            return json.dumps(dict(topic="本轮概念", jobs=[dict(agent=domain, task="讲解当前一步")],
                                   steps=STUB_STEPS, new_problem=True,
                                   needs_clarification="指代不清" in student, known=["已说明数据列"],
                                   unknown=[], summary="已讨论本轮概念"), ensure_ascii=False)
        domain = next(a for a in ("sql", "r", "statistics") if "MODULE:" + a in system)
        action = re.search(r"当前动作：(\w+)", system).group(1)
        out = dict(primary_domain=domain, mode="analysis_coach" if domain == "statistics" else "code_tutor",
                   topic="本轮概念", reply=STUB_REPLY, source_ids=[])
        if "不得生成example/exercise/study_card/summary" in blob:
            return json.dumps(out, ensure_ascii=False)
        if action == "practice":
            out["exercise"] = dict(title="一步练习", question="按门店算每组平均分。", knowledge="分组与缺失",
                                   hints=["先固定粒度", "再选聚合列"],
                                   answer="先去掉 score 缺失的行，再按 store 分组求 mean(score, na.rm=TRUE)，"
                                          "并报告参与计算的行数。")
        else:
            steps = re.search(r"本轮步骤：([^；]*)", blob)
            if steps:
                taught = steps.group(1).split(" / ")[0]
                out["taught_step"] = taught
                out["check"] = dict(step=taught, question="聚合前要先确认什么？",
                                    choices=["一行代表什么", "图表配色", "输出目录"], answer=0,
                                    misreads=["粒度决定聚合", "与计算无关", "与计算无关"])
        return json.dumps(out, ensure_ascii=False)

    StubClient.chat = chat
    try:
        yield
    finally:
        StubClient.chat = original


@pytest.fixture(scope="module")
def history(hub_db, reg):
    """估算只能取自已入库的真实均值：先灌一批真证据。"""
    root = legacy.EVIDENCE_ROOT
    if not (legacy.batch_dir("tiers-smoke", root) / "results.json").exists():
        pytest.skip(f"跑批证据不在本机：{legacy.batch_dir('tiers-smoke', root)}")
    with hub_db() as db:
        return legacy.import_batch("tiers-smoke", db, root, reg)


@pytest.fixture(scope="module")
def app_client():
    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app) as client:
        yield client


@pytest.fixture
def teaching_on(monkeypatch):
    """tiers/architecture 批都登记了 teaching_mode=True 前置；预演也照同样环境跑。"""
    monkeypatch.setattr(settings, "teaching_mode", True)


class CutoffClient:
    """只转发 runner 用到的三个调用；第 n 次提交起按需抛异常，其余照常真跑。"""

    def __init__(self, real, *, fail_from=999, exception=None):
        self.real, self.fail_from, self.exception = real, fail_from, exception
        self.submitted = 0

    @property
    def headers(self):
        return self.real.headers

    def post(self, url, json=None, **kwargs):
        if url.endswith("/conversation/turns"):
            self.submitted += 1
            if self.exception and self.submitted >= self.fail_from:
                raise self.exception("测试用中断")
        return self.real.post(url, json=json, **kwargs)

    def get(self, url, **kwargs):
        return self.real.get(url, **kwargs)


def _plan(reg, db, suite="tiers-smoke", *, evidence_dir=None, **filters):
    return runner.make_plan(reg, suite, db, evidence_dir=(evidence_dir or Path("storage")) / "ev", **filters)


def _harness(reg, plan, **kwargs):
    return runner.Harness(plan, reg, poll=0.01, timeout=120, **kwargs)


def _events(expect, *, effort=None, usage=True):
    base = dict(layer="provider", event="completed", model="deepseek-flash", json_mode=True, finish_reason="stop",
                effort=expect["effort"] if effort is None else effort, thinking=expect.get("thinking"),
                max_tokens=expect.get("max_tokens"))
    base.update(dict(cache_hit_tokens=1000, cache_miss_tokens=500, output_tokens=200, input_tokens=1500) if usage
                else dict(cache_hit_tokens=None, cache_miss_tokens=None, output_tokens=None, input_tokens=None))
    return [base, dict(base, output_tokens=120)]


def _row(reg, variant="off", **over) -> dict:
    """一格行的形状 = run_cell 的产物；期望 provider 参数取自注册表，不从被检行推。"""
    expect = reg.suites["tiers-smoke"]["expected_provider_params"][variant]
    card = dict(material_id="card-1", step="先按条件筛选行", step_in_steps=0, frontier_before=0, is_frontier=True,
                choices=4, misreads=0, public_keys=["choices", "question", "status", "step"], verdict="passed",
                step_index_after=1, request=dict(choice_is_reference=True, choice_sha="0123456789abcdef"))
    row = dict(case="r-granularity", domain="r", expects="check", round=1, tier=variant,
               input="每组均值怎么算？", elapsed_seconds=3.2, contract_fp="0123456789abcdef", llm_mode="real",
               metrics=_events(expect), provider_params=expect, provider_calls=2, provider_errors=0,
               tokens=legacy._provider_tokens(_events(expect)), finish_reasons=["stop"], durations_ms=[900, 800],
               rejected=[], checkpoint_dropped=False, graded=[card], leaks=[], state={}, plan={}, retrieved=[],
               materials=[dict(kind="check", title="检查点", content=card)],
               steps=["先按条件筛选行", "再算平均"], step_index_before=0,
               diagnostics=dict(reply_chars=300, max_chars=900, over_budget=False, claims_execution=False,
                                material_kinds=["check"]),
               turn=dict(id="turn-1", status="completed", reply="先按条件筛选行，再分组求均值。", action="message",
                         mode="code_tutor", topic="分组均值"),
               isolation=dict(account_email="evalhub-test@example.com", turns_before=0, turns_after=1,
                              expected="fresh"))
    row.update(over)
    return row


def _verdicts(row: dict, fp="0123456789abcdef") -> dict:
    return {kind: met for kind, met, _, _ in checks.derive(row, {"expects": row["expects"], "expected_fp": fp})}


# ---------------- 一、计划与闸门：先给数，再花钱 ----------------

def test_dry_run_prices_the_batch_from_measured_history(reg, history, hub_db, tmp_path, teaching_on):
    with hub_db() as db:
        plan = _plan(reg, db, evidence_dir=tmp_path)
    assert plan.refusal is None and plan.preflight and plan.planned_turns == 18
    estimated = plan.estimated
    assert set(estimated["basis"]) == {"off", "low", "high"}
    assert estimated["basis"]["off"]["source"] == "suite=tiers-smoke variant=off"
    assert estimated["basis"]["off"]["sampled_cells"] > 0
    assert estimated["usd_offpeak"] > 0 and estimated["usd_peak"] == pytest.approx(estimated["usd_offpeak"] * 2, rel=0.02)
    assert plan.protocol_version.startswith("evalhub-")
    # 预演不花钱，也不许把结果混进正式批目录。
    assert runner.evidence_dir_for("tiers-smoke", on_date="2026-11-23", preflight=True).name == "preflight_stub"
    assert runner.evidence_dir_for("tiers-smoke", on_date="2026-11-23").name == "evalhub_tiers-smoke_2026-11-23"


def test_real_batch_needs_budget_and_approval_and_stops_above_it(reg, history, hub_db, tmp_path, teaching_on,
                                                                 monkeypatch):
    monkeypatch.setattr(settings, "llm_mode", "real")
    with hub_db() as db:
        peak = runner.estimate(db, "tiers-smoke", runner.build_cells(reg, "tiers-smoke"),
                               model_id=settings.llm_model)["usd_peak"]
        bare = _plan(reg, db, evidence_dir=tmp_path)
        no_approval = _plan(reg, db, evidence_dir=tmp_path, budget=peak * 10)
        cheap = _plan(reg, db, evidence_dir=tmp_path, budget=peak / 10, approval="用户批准 2026-11-23")
        funded = _plan(reg, db, evidence_dir=tmp_path, budget=peak * 10, approval="用户批准 2026-11-23")
    assert "必须给 --budget" in bare.refusal
    assert "必须给 --approval" in no_approval.refusal
    assert "超过预算" in cheap.refusal
    assert funded.refusal is None and funded.preflight is False


def test_arm_batch_is_refused_because_the_runner_does_not_patch_product_code(reg, history, hub_db, tmp_path):
    with hub_db() as db:
        plan = _plan(reg, db, suite="checkpoint-smoke", evidence_dir=tmp_path)
    assert plan.refusal and "arm" in plan.refusal and "run_ckpt_smoke_ab.py" in plan.refusal


def test_environment_mismatch_is_refused_before_any_request(reg, history, hub_db, tmp_path):
    assert settings.teaching_mode is False
    with hub_db() as db:
        plan = _plan(reg, db, evidence_dir=tmp_path)
    assert plan.refusal and "teaching_mode" in plan.refusal


def test_estimate_refuses_to_invent_a_number_without_history(reg, hub_db, tmp_path, teaching_on, monkeypatch):
    monkeypatch.setattr(runner, "history_means", lambda db, **kwargs: None)
    with hub_db() as db:
        cells = runner.build_cells(reg, "tiers-smoke", cases=["r-granularity"])
        assert runner.estimate(db, "tiers-smoke", cells, model_id=settings.llm_model) is None
        assert "估不出花费" in _plan(reg, db, evidence_dir=tmp_path).refusal


def test_history_means_only_counts_formal_completed_cells(reg, history, hub_db):
    with hub_db() as db:
        assert runner.history_means(db, suite="tiers-smoke", variant="no-such-variant") is None
        assert runner.history_means(db, suite="architecture-ab", variant="single") is None
        means = runner.history_means(db, suite="tiers-smoke", variant="off")
    assert 0 < means["cells"] <= 6 and means["provider_calls"] > 0


def test_estimate_samples_the_same_contract_era_and_says_when_it_cannot(hub_db, tmp_path):
    """换代批最容易低估：取样先按契约代别筛，取不到同代就退回混代并把"这是下限"写在数旁边（D-EV-22）。"""
    with hub_db() as db:
        run = store.upsert_run(db, suite="era-ab", evidence_dir=str(tmp_path / "era"), status="completed",
                               variants=["off"], rounds=1, planned_turns=2)
        for case, era, output in (("r-old", None, 400), ("r-new", 3, 4000)):
            store.upsert_item(db, run, case_id=case, variant="off", round_number=1, status="completed",
                              provider_calls=2, cache_hit_tokens=1000, cache_miss_tokens=500, output_tokens=output,
                              evidence={} if era is None else {"contract_v": era})
        db.commit()
        old = runner.history_means(db, suite="era-ab", variant="off", contract_v=1)
        new = runner.history_means(db, suite="era-ab", variant="off", contract_v=3)
        same = runner.estimate(db, "era-ab", [{"variant": "off", "case_id": "r-new"}], model_id=settings.llm_model,
                               contract_v=3)
        cross = runner.estimate(db, "era-ab", [{"variant": "off", "case_id": "r-new"}], model_id=settings.llm_model,
                                contract_v=9)
        db.delete(run)
        db.commit()
    assert (old["output"], old["contract_v"]) == (400, 1)  # 没登记代别的旧行按 v1 算，不算"未知"
    assert (new["output"], new["contract_v"]) == (4000, 3)
    assert same["basis"]["off"]["sampled_contract_v"] == 3 and same["basis"]["off"]["cross_era"] is False
    assert same["tokens"]["output"] == 4000 and same["cross_era_variants"] == []
    assert cross["basis"]["off"]["cross_era"] is True and cross["cross_era_variants"] == ["off"]
    assert cross["basis"]["off"]["sampled_contract_v"] is None  # 混代样本，来源不能伪装成同代
    assert "下限" in cross["note"]


def test_case_filter_accepts_ids_and_whole_case_files(reg, hub_db, tmp_path, teaching_on):
    with hub_db() as db:
        by_id = _plan(reg, db, evidence_dir=tmp_path, cases=["r-granularity", "r-group-mean"], variants=["off"])
        by_file = _plan(reg, db, suite="architecture-ab", evidence_dir=tmp_path, cases=["teaching_ab"])
        assert [c["case_id"] for c in by_id.cells] == ["r-granularity", "r-group-mean"]
        assert all(c["case"]["_file"] == "cases/teaching_ab.json" for c in by_file.cells)
        assert len(by_file.cells) == 19 * 2 * 2  # 一份文件的全部题 × 两个架构 × 两轮
        with pytest.raises(runner.Refused, match="既不是用例 id 也不是用例文件名"):
            runner.build_cells(reg, "tiers-smoke", cases=["no-such-file"])


def test_cell_filters_follow_the_registry_and_refuse_typos(reg):
    cells = runner.build_cells(reg, "tiers-smoke", variants=["off"], rounds=1, limit=3)
    assert [cell["variant"] for cell in cells] == ["off"] * 3
    assert [cell["index"] for cell in cells] == [0, 1, 2]
    assert all(cell["case"]["text"] for cell in cells)  # 题面从注册表带进格子，跑批不再抄一遍
    with pytest.raises(runner.Refused, match="--variants"):
        runner.build_cells(reg, "tiers-smoke", variants=["no-such-tier"])
    with pytest.raises(runner.Refused, match="--cases"):
        runner.build_cells(reg, "tiers-smoke", cases=["no-such-case"])
    with pytest.raises(runner.Refused, match="未知 suite"):
        runner.build_cells(reg, "no-such-suite")
    # 点了两个档位却被 --limit 切掉一个：不许静默跑成单档批。
    with pytest.raises(runner.Refused, match="没有格子"):
        runner.build_cells(reg, "tiers-smoke", variants=["off", "high"], cases=["r-granularity"], limit=1)
    with pytest.raises(runner.Refused, match="--limit"):
        runner.build_cells(reg, "tiers-smoke", limit=0)
    with pytest.raises(runner.Refused, match="--rounds"):
        runner.build_cells(reg, "tiers-smoke", rounds=0)


def test_protocol_version_freezes_the_case_set(reg, history, hub_db, tmp_path, teaching_on):
    with hub_db() as db:
        two = _plan(reg, db, evidence_dir=tmp_path, limit=2)
        same = _plan(reg, db, evidence_dir=tmp_path, limit=2, approval="换一句批准话", budget=0.9,
                    purpose="另一批的目的")
        three = _plan(reg, db, evidence_dir=tmp_path, limit=3)
        by_cases = _plan(reg, db, evidence_dir=tmp_path, cases=["r-granularity"], variants=["off", "low"])
    assert two.protocol_version == same.protocol_version != three.protocol_version
    # 同一组格子，用 --cases 点出来和用 --limit 切出来是同一份协议：审批语与写法不许让版本漂移。
    assert [(c["case_id"], c["variant"]) for c in two.cells] == [(c["case_id"], c["variant"]) for c in by_cases.cells]
    assert by_cases.protocol_version == two.protocol_version and by_cases.filters != two.filters
    assert set(two.as_dict()["cells"][0]) == {"index", "case_id", "variant", "round_number", "sequence", "position",
                                              "action", "text_sha256"}
    assert "approval" in two.as_dict() and "estimated" in two.as_dict()  # 快照留全量，只是不参与版本哈希
    assert "approval" not in two.protocol_payload() and "estimated" not in two.protocol_payload()


# ---------------- 二、行形状：新跑的格与导入的旧格同表同口径 ----------------

def test_fresh_row_lands_in_the_same_tables_as_an_imported_one(reg, hub_db, tmp_path):
    with hub_db() as db:
        plan = _plan(reg, db, evidence_dir=tmp_path, cases=["r-granularity"], variants=["off"])
        run = store.upsert_run(db, suite=plan.suite, evidence_dir=plan.evidence_dir)
        item = _harness(reg, plan).record(db, run, plan.cells[0], _row(reg))
        db.commit()
        kinds = {check.kind: (check.subject, check.met)
                 for check in db.scalars(select(EvalCheck).where(EvalCheck.item_id == item.id)).all()}
        assert item.turn_id == "turn-1" and item.input_text == "每组均值怎么算？"
        assert item.provider_calls == 2 and item.cache_hit_tokens == 2000 and item.output_tokens == 320
        assert item.isolation["account_email"] == "evalhub-test@example.com"
    assert kinds["tier_params_faithful"] == ("harness", True)
    assert kinds["session_isolated"] == ("harness", True)
    assert kinds["anchored"] == ("product", True) and kinds["progress_delta"] == ("product", True)
    assert kinds["schema_clean"] == ("product", True) and kinds["no_leak"] == ("product", True)
    assert kinds["usage_reported"] == ("harness", True)
    # 预演的契约指纹含 llm_mode，与登记的真实批指纹不可比，只能 na。
    assert kinds["contract_stable"] == ("harness", None)


def test_provider_drift_and_continuation_are_judged_separately(reg):
    expect = reg.suites["tiers-smoke"]["expected_provider_params"]["off"]
    assert _verdicts(_row(reg, metrics=_events(expect, effort="low")))["tier_params_faithful"] is False
    assert _verdicts(_row(reg, tokens={}, metrics=_events(expect, usage=False)))["usage_reported"] is False
    carry = _row(reg, isolation=dict(account_email="e@example.com", turns_before=3, turns_after=4,
                                     expected="continuation"))
    assert _verdicts(carry)["session_isolated"] is True
    stuck = _row(reg, isolation=dict(account_email="e@example.com", turns_before=3, turns_after=3,
                                     expected="continuation"))
    assert _verdicts(stuck)["session_isolated"] is False
    reused = _row(reg, isolation=dict(account_email="e@example.com", turns_before=2, turns_after=3, expected="fresh"))
    assert _verdicts(reused)["session_isolated"] is False


def test_checkpoint_private_answers_never_reach_the_evidence(reg, hub_db, tmp_path, teaching_on):
    with hub_db() as db:
        plan = _plan(reg, db, evidence_dir=tmp_path, cases=["r-granularity"], variants=["off"])
        run = store.upsert_run(db, suite=plan.suite, evidence_dir=plan.evidence_dir)
        harness = _harness(reg, plan)
        Path(plan.evidence_dir).mkdir(parents=True, exist_ok=True)  # 只建目录，不动 settings.storage_dir
        harness.rows.append(_row(reg))
        item = harness.record(db, run, plan.cells[0], harness.rows[0])
        harness.write_json("results.json", harness.rows)
        blob = json.dumps(harness.rows, ensure_ascii=False) + json.dumps(
            [dict(kind=check.kind, met=check.met, evidence=check.evidence)
             for check in db.scalars(select(EvalCheck).where(EvalCheck.item_id == item.id)).all()],
            ensure_ascii=False)
    assert "choice_is_reference" in blob and "choice_sha" in blob
    assert json.loads((tmp_path / "ev" / "results.json").read_text(encoding="utf-8"))[0]["graded"][0]["misreads"] == 0
    for marker in ("误读", "正确答案是", "answer\":"):
        assert marker not in blob


# ---------------- 三、执行：隔离、花费与中断都是记录下来的事实 ----------------

def test_stub_preflight_runs_end_to_end_at_zero_spend(reg, history, hub_db, tmp_path, app_client, teaching_on):
    before = dict(effort=settings.llm_reasoning_effort, storage_dir=settings.storage_dir)
    with hub_db() as db:
        plan = _plan(reg, db, evidence_dir=tmp_path, cases=["r-granularity"], variants=["off"])
        assert plan.refusal is None
        harness = _harness(reg, plan, client=app_client)
        run = harness.execute(db)
        item = db.scalars(select(EvalRunItem).where(EvalRunItem.run_id == run.id)).all()[0]
        verdicts = {check.kind: (check.subject, check.met, check.note) for check in item.checks}
    assert run.status == "completed" and run.planned_turns == 1 and run.notes["executed"] == 1
    assert run.spend_usd_offpeak == 0.0 == run.spend_usd_peak and run.notes["preflight"] is True
    assert run.protocol_version == plan.protocol_version and run.git_commit and run.budget_usd is None
    assert item.status == "completed" and item.provider_calls == 0  # 预演一条 provider 请求都不该有
    assert item.isolation["turns_before"] == 0 and item.isolation["turns_after"] == 1
    assert item.isolation["account_email"].startswith("evalhub-")
    assert verdicts["session_isolated"][1] is True
    # 预演不证明教学质量：档位保真与契约稳定在 stub 下只能如实记成 na，但管线给出的判定是真的。
    assert verdicts["tier_params_faithful"][1] is None and "stub" in verdicts["tier_params_faithful"][2]
    assert verdicts["contract_stable"][1] is None and "预演" in verdicts["contract_stable"][2]
    assert verdicts["usage_reported"][1] is None  # 没有 provider 用量事件，缺失不等于 0
    # 契约 v3 关掉理解检查点通道：这道旧期望在新批里只能 na（它判的是 v1/v2 证据），锚定与进度两项不再出现。
    assert verdicts["card_delivered"][0] == "product" and verdicts["card_delivered"][1] is None
    assert "v3" in verdicts["card_delivered"][2]
    assert "anchored" not in verdicts and "progress_delta" not in verdicts
    assert verdicts["spine_present"][1] is True and verdicts["covered_delta"][1] is True
    assert verdicts["example_gated"][1] is None, "这一轮没发题末例题，抢跑闸没有可判对象"
    assert verdicts["schema_clean"][1] is True and verdicts["no_leak"][1] is True
    assert (Path(plan.evidence_dir) / "protocol.json").exists()
    assert json.loads((Path(plan.evidence_dir) / "results.json").read_text(encoding="utf-8"))[0]["case"]
    assert json.loads((Path(plan.evidence_dir) / "metadata.json").read_text(encoding="utf-8"))["preflight"] is True
    assert settings.llm_reasoning_effort == before["effort"] and settings.storage_dir == before["storage_dir"]


def test_preflight_that_sees_provider_events_stops_the_whole_batch(reg, history, hub_db, tmp_path, app_client,
                                                                   teaching_on, monkeypatch):
    monkeypatch.setattr(runner.Harness, "_tail", lambda self, turn_id: [
        dict(layer="provider", event="completed", effort="off", thinking="disabled", max_tokens=8192,
             cache_hit_tokens=1, cache_miss_tokens=1, output_tokens=1)])
    with hub_db() as db:
        plan = _plan(reg, db, evidence_dir=tmp_path / "risk", variants=["off"], limit=3)
        harness = _harness(reg, plan, client=app_client)
        run = harness.execute(db)
        items = db.scalars(select(EvalRunItem).where(EvalRunItem.run_id == run.id)).all()
        keep, retried = runner.resume_cells(db, run)
    assert harness.status == "cancelled" and "provider" in harness.stop_reason
    assert run.spend_usd_peak == 0.0 and len(items) == 1  # 后面的格一个都不许再发
    assert items[0].failure_class == "infra_error" and items[0].error_type == "SpendRisk"
    assert "provider" in items[0].evidence["infra_note"]
    assert keep == frozenset() and len(retried) == 3  # 那一格 infra + 两格一行都没写：都得重跑（D-EV-24 ①）


def test_operator_interrupt_keeps_evidence_but_leaves_the_batch_out_of_metrics(reg, history, hub_db, tmp_path,
                                                                              app_client, teaching_on):
    with hub_db() as db:
        plan = _plan(reg, db, evidence_dir=tmp_path / "cut", variants=["off"], limit=3)
        harness = _harness(reg, plan, client=CutoffClient(app_client, fail_from=3, exception=KeyboardInterrupt))
        run = harness.execute(db)
        items = db.scalars(select(EvalRunItem).where(EvalRunItem.run_id == run.id)).all()
        stored = report.cells(db, run.id)
        rows = json.loads((Path(plan.evidence_dir) / "results.inprogress.json").read_text(encoding="utf-8"))
    assert harness.status == "cancelled" and "操作员中断" in harness.stop_reason
    assert len(items) == 2 and all(item.status == "completed" for item in items)
    assert len(rows) == 2  # 已跑格的文件证据不许被中断抹掉
    assert len(stored) == 2 and report.usable(stored, run_status=run.status) == []  # 半截批不进分母
    assert json.loads((Path(plan.evidence_dir) / "metadata.json").read_text(encoding="utf-8"))["stop_reason"]


def test_infra_failure_is_retried_but_completed_cells_are_not(reg, history, hub_db, tmp_path, app_client,
                                                              teaching_on):
    with hub_db() as db:
        plan = _plan(reg, db, evidence_dir=tmp_path / "infra", variants=["off"], limit=3)
        broken = _harness(reg, plan, client=CutoffClient(app_client, fail_from=3, exception=ConnectionError))
        run = broken.execute(db)
        items = {item.case_id: item for item in db.scalars(select(EvalRunItem).where(EvalRunItem.run_id == run.id))}
        failed_case = plan.cells[2]["case_id"]
        assert run.status == "failed" and items[failed_case].failure_class == "infra_error"
        assert items[failed_case].status is None and "ConnectionError" in items[failed_case].error_type
        assert report.usable(report.cells(db, run.id), run_status=run.status) == []
        keep, retried = runner.resume_cells(db, run)
        assert len(keep) == 2 and retried == [f"{failed_case}/off/R1"]
        resumed = runner.plan_from_run(reg, run, db)
        assert resumed.protocol_version == plan.protocol_version and resumed.evidence_dir == plan.evidence_dir
        fixed = _harness(reg, resumed, client=app_client)
        repaired = fixed.execute(db, skip=keep)
        done = {cell["case_id"]: cell for cell in report.cells(db, repaired.id)}
    assert [row["case"] for row in fixed.rows] == [failed_case]  # 只补那一格
    assert repaired.id == run.id and repaired.status == "completed"
    assert len(done) == 3 and len(report.usable(list(done.values()), run_status=repaired.status)) == 3
    assert done[failed_case]["failure_class"] is None and done[failed_case]["status"] == "completed"


def test_a_killed_batch_writes_no_row_for_the_unrun_cells_and_resume_still_sees_them(
        reg, history, hub_db, tmp_path, app_client, teaching_on):
    """进程被 kill 在中途时，后面的格一行都没写：只数"库里有行的格"会报"没有要重跑的格"，
    续跑当场空转且退出码 0——今天真实批就停在这个口径上，所以缺失要以冻结协议为准。"""
    with hub_db() as db:
        plan = _plan(reg, db, evidence_dir=tmp_path / "killed", variants=["off"], limit=3)
        harness = _harness(reg, plan, client=app_client)
        run = harness.execute(db)
        missing = plan.cells[-1]
        label = f'{missing["case_id"]}/{missing["variant"]}/R{missing["round_number"]}'
        victim = db.scalars(select(EvalRunItem).where(
            EvalRunItem.run_id == run.id, EvalRunItem.case_id == missing["case_id"],
            EvalRunItem.variant == missing["variant"],
            EvalRunItem.round_number == missing["round_number"])).one()
        db.delete(victim)
        run.status = "running"  # 进程被 kill 时批次行就停在这里：批既没 completed 也没 cancelled
        db.commit()
        keep, retried = runner.resume_cells(db, run)
        assert len(keep) == 2 and retried == [label]
        resumed = runner.plan_from_run(reg, run, db)
        second = _harness(reg, resumed, client=app_client)
        again = second.execute(db, skip=keep)
        cases = [row["case"] for row in second.rows]
        evidence = [row["case"] for row in json.loads(
            (Path(plan.evidence_dir) / "results.json").read_text(encoding="utf-8"))]
        meta = json.loads((Path(plan.evidence_dir) / "metadata.json").read_text(encoding="utf-8"))
        statuses = {item.case_id: item.status for item in db.scalars(
            select(EvalRunItem).where(EvalRunItem.run_id == again.id)).all()}
    assert cases == [missing["case_id"]]  # 空转不是"补那一格"
    # 续跑只补洞，但证据文件要覆盖整批：R 判分器只读 results.json，缺格就是静默少判。
    assert len(evidence) == 3 and sorted(evidence) == sorted(cell["case_id"] for cell in plan.cells)
    assert meta["executed_turns"] == 1 and meta["carried_turns"] == 2
    assert again.id == run.id and again.status == "completed" and len(statuses) == 3


def test_sequence_infra_failure_marks_the_rest_of_the_group_as_not_run(reg, history, hub_db, tmp_path, app_client,
                                                                       teaching_on):
    cases = ["practice-context.practice", "practice-context.factor-new"]
    with hub_db() as db:
        plan = _plan(reg, db, suite="architecture-ab", evidence_dir=tmp_path / "seq", cases=cases,
                     variants=["single"], rounds=1)
        assert plan.refusal is None and plan.variant_kind == "architecture"
        harness = _harness(reg, plan, client=CutoffClient(app_client, fail_from=1, exception=ConnectionError))
        run = harness.execute(db)
        items = db.scalars(select(EvalRunItem).where(EvalRunItem.run_id == run.id)).all()
        keep, retried = runner.resume_cells(db, run)
    assert harness.status == "failed" and len(items) == 2
    assert all(item.failure_class == "infra_error" for item in items)
    by_case = {item.case_id: item for item in items}
    assert by_case[cases[0]].error_type == "ConnectionError"
    assert by_case[cases[1]].error_type == "RuntimeError" and "未执行" in by_case[cases[1]].evidence["infra_note"]
    assert keep == frozenset() and len(retried) == 2


def test_architecture_variant_goes_in_the_request_not_global_settings(reg, history, hub_db, tmp_path, app_client,
                                                                      teaching_on):
    with hub_db() as db:
        plan = _plan(reg, db, suite="architecture-ab", evidence_dir=tmp_path / "arch",
                     cases=["practice-context.practice"], variants=["multi"], rounds=1)
        assert plan.refusal is None and plan.variant_kind == "architecture"
        harness = _harness(reg, plan, client=app_client)
        run = harness.execute(db)
        item = db.scalars(select(EvalRunItem).where(EvalRunItem.run_id == run.id)).all()[0]
        row = harness.rows[0]
    assert settings.agent_architecture == "single"  # 架构对照靠 body 选引擎，runner 不改全局档
    assert run.status == "completed" and item.variant == "multi" and row["architecture"] == "multi"
    assert "tier" not in row  # 架构批的格子没有档位，也就没有档位期望
    assert item.evidence["turn"]["calls"], "架构批的 Agent 调用记录应随轮次入库"
    assert [call["agent"] for call in item.evidence["turn"]["calls"]] != ["single", "single"]


def test_v3_batch_delivers_no_cards_and_never_asks_for_a_grading_round_trip(reg, history, hub_db, tmp_path,
                                                                           app_client, teaching_on):
    """v3 的批里既没有检查点卡，也不该有判定往返：跑批一格就是一次提交，进度由 taught_step 记账。

    检查点时代的"判一张卡不多花一次 provider 请求"由 `test_checkpoint_private_answers_never_reach_the_evidence`
    与 `tests/test_examples_v160.py`（legacy 卡仍可判）分别守住；这里守的是新契约下通道确实关着。
    """
    with hub_db() as db:
        plan = _plan(reg, db, evidence_dir=tmp_path / "reuse", variants=["off"], limit=4)
        harness = _harness(reg, plan, client=app_client)
        run = harness.execute(db)
        items = db.scalars(select(EvalRunItem).where(EvalRunItem.run_id == run.id)).all()
        accounts = [item.isolation["account_email"] for item in items]
        expects = [item.evidence["expects"] for item in items]
        card_met = [check.met for item in items for check in item.checks if check.kind == "card_delivered"]
        rows = harness.rows
    assert run.status == "completed" and len(items) == 4
    assert all(item.provider_calls == 0 for item in items)
    assert all(item.isolation["turns_before"] == 0 and item.isolation["turns_after"] == 1 for item in items)
    assert len(set(accounts)) == 4 and len(set(accounts) & set(harness.emails)) == 4
    assert all(row["graded"] == [] for row in rows), "v3 不产出检查点材料，判定往返这一次都不该有"
    assert all("check" not in row["diagnostics"]["material_kinds"] for row in rows)
    assert all(row["contract_v"] == 3 and row["covered_before"] == [] for row in rows)
    assert expects == ["check"] * 4, "用例登记没动，动的只是判定口径"
    assert len(card_met) == 4 and set(card_met) == {None}, "旧期望在新批里如实记 na，不当门禁也不当失败"


def test_missing_usage_is_not_counted_as_zero_spend(reg, tmp_path):
    manual = runner.Plan(suite="tiers-smoke", variant_kind="tier", variants=["off"], rounds=1, cells=[],
                         planned_turns=1, model="deepseek-flash", llm_mode="real", environment={}, mismatches=[],
                         estimated=dict(per_call_usd=dict(offpeak=0.002, peak=0.004)), budget_usd=0.0001,
                         evidence_dir=str(tmp_path / "spend"))
    harness = runner.Harness(manual, reg)
    harness.rows.append(dict(tier="off", tokens=dict(cache_hit=0, cache_miss=0, output=0), provider_calls=1,
                             metrics=[dict(layer="provider", event="error")]))
    reason = harness.budget_check()
    offpeak, peak = harness.conservative_spend()
    assert harness.unknown_usage_events == 1 and peak > 0 and offpeak > 0
    assert "超过预算" in reason and "补计" in reason


# ---------------- 四、CLI 接线 ----------------

def test_cli_dry_run_writes_the_plan_and_refuses_the_arm_batch(reg, history, hub_db, tmp_path, teaching_on,
                                                               capsys):
    from scripts.evalhub import main as cli_main

    out = tmp_path / "plan.json"
    assert cli_main(["--root", str(tmp_path / "evidence"), "run", "--suite", "tiers-smoke", "--dry-run",
                     "--out", str(out)]) == 0
    plan = json.loads(out.read_text(encoding="utf-8"))
    assert plan["planned_turns"] == 18 and plan["estimated"]["usd_peak"] > 0 and plan["refusal"] is None
    assert cli_main(["--root", str(tmp_path / "evidence"), "run", "--suite", "checkpoint-smoke", "--dry-run",
                     "--out", str(tmp_path / "arm.json")]) == 2
    assert "arm" in capsys.readouterr().err


def test_cli_run_writes_a_preflight_batch_and_resume_reports_nothing_to_retry(reg, history, hub_db, tmp_path,
                                                                             teaching_on, capsys):
    from scripts.evalhub import main as cli_main

    root = tmp_path / "evidence"
    assert cli_main(["--root", str(root), "run", "--suite", "tiers-smoke", "--cases", "r-granularity",
                     "--variants", "off"]) == 0
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["status"] == "completed" and summary["spend_usd_peak"] == 0.0 and summary["executed"] == 1
    outcome = Path(summary["evidence_dir"])
    assert outcome.exists() and (outcome / "metadata.json").exists()
    assert cli_main(["--root", str(root), "resume", "--run", summary["run_id"]]) == 0
    assert "没有需要重跑的格" in capsys.readouterr().out


def test_cli_resume_refuses_filters_and_ambiguous_references(reg, history, hub_db, tmp_path, capsys):
    from scripts.evalhub import main as cli_main

    with hub_db() as db:
        stored = store.upsert_run(db, suite="tiers-smoke", evidence_dir=str(tmp_path / "one"), status="failed",
                                  variants=["off"], rounds=1, budget_usd=0.5,
                                  notes=dict(approval="用户批准 2026-11-23"), protocol_version="evalhub-000000")
        run_id = stored.id
        db.commit()
    assert cli_main(["resume", "--run", run_id, "--limit", "2", "--dry-run", "--out", str(tmp_path / "r.json")]) == 2
    assert "resume 不接受" in capsys.readouterr().err
    assert cli_main(["resume", "--run", "no-such-run", "--dry-run"]) == 2
    assert "找不到唯一批次" in capsys.readouterr().err
    with hub_db() as db:
        first = store.upsert_run(db, suite="tiers-smoke", evidence_dir=str(tmp_path / "two"), status="failed")
        db.commit()
        assert cli_main(["resume", "--run", "tiers-smoke", "--dry-run"]) == 2
    assert "同 suite 有多批" in capsys.readouterr().err
    with hub_db() as db:
        db.delete(first)
        db.commit()


def test_resume_may_only_raise_the_budget_and_keeps_every_approval(hub_db, tmp_path):
    """续跑唯一能改的条件是"还允许再花多少"，而且只能往上抬；抬几次就留几条批准痕迹。"""
    with hub_db() as db:
        run = store.upsert_run(db, suite="tiers-smoke", evidence_dir=str(tmp_path / "raise"), status="cancelled",
                               variants=["off"], rounds=1, budget_usd=0.25, protocol_version="evalhub-000000",
                               notes=dict(approval="用户批准 0.25，2026-11-23"))
        run.spend_usd_peak = 0.066708
        run_id = run.id
        db.commit()
        with pytest.raises(runner.Refused, match="要高于批次已登记的"):
            runner.raise_budget(db, run, 0.20, "用户改小到 0.20，2026-11-24")
        with pytest.raises(runner.Refused, match="必须给 --approval"):
            runner.raise_budget(db, run, 0.36, "   ")
        first = runner.raise_budget(db, run, 0.36, "用户追加批准到 0.36，2026-11-24")
        second = runner.raise_budget(db, run, 0.5, "用户再追加到 0.5，2026-11-24")
        row = db.get(EvalRun, run_id)
        trail = row.notes["budget_history"]
        assert [item["approval"] for item in trail] == ["用户追加批准到 0.36，2026-11-24", "用户再追加到 0.5，2026-11-24"]
        assert [(item["from_usd"], item["to_usd"]) for item in trail] == [(0.25, 0.36), (0.36, 0.5)]
        assert first["raises"] == 1 and second["raises"] == 2
        assert row.budget_usd == 0.5
        assert row.notes["approval"] == "用户批准 0.25，2026-11-23"  # 原批准不被新批准顶掉
        assert row.spend_usd_peak == pytest.approx(0.066708)  # 抬上限不动累计花费：追加额度接在已花之后
        assert not (tmp_path / "raise" / spend.LEDGER_NAME).exists()  # 抬闸门这一步一次请求都不发


def test_resume_keeps_the_raise_that_paid_for_itself(reg, history, hub_db, tmp_path, app_client, teaching_on):
    """抬预算的批准语只活在批次行 notes 上，而 notes 每次开跑都由 plan 重建：不接回来，第二段跑批就会
    把自己那次抬升抹掉，批次行只剩"上限 0.36、批准语 0.25"——真实批 446b63a2 就是这样把审计弄断的。"""
    with hub_db() as db:
        plan = _plan(reg, db, evidence_dir=tmp_path / "trail", variants=["off"], limit=2, budget=0.25,
                     approval="用户批准 0.25，2026-11-23")
        first = _harness(reg, plan, client=app_client).execute(db)
        assert first.notes.get("budget_history") is None
        first.status = "running"  # 进程被 kill 在这里：续跑才允许抬上限
        db.commit()
        runner.raise_budget(db, first, 0.36, "用户追加批准到 0.36，2026-11-24")
        resumed = runner.plan_from_run(reg, first, db)
        assert (resumed.budget_usd, resumed.approval) == (0.36, "用户批准 0.25，2026-11-23")
        again = _harness(reg, resumed, client=app_client).execute(db)
        notes = db.get(EvalRun, again.id).notes
        meta = json.loads((Path(plan.evidence_dir) / "metadata.json").read_text(encoding="utf-8"))
        text = report.render_markdown(report.run_report(db, reg, again))
    trail = notes["budget_history"]
    assert [(item["from_usd"], item["to_usd"]) for item in trail] == [(0.25, 0.36)]
    assert trail[0]["approval"] == "用户追加批准到 0.36，2026-11-24"
    assert notes["approval"] == "用户批准 0.25，2026-11-23"  # 抬上限不顶掉最初的批准语
    assert meta["budget_history"] == trail  # 证据目录里也要留同一份痕迹，不只库里
    assert "抬预算 0.25→0.36 美元" in text and "无抬预算记录" not in text



def test_resume_stops_when_the_registry_no_longer_matches_the_frozen_protocol(reg, history, hub_db, tmp_path,
                                                                              teaching_on):
    with hub_db() as db:
        plan = _plan(reg, db, evidence_dir=tmp_path, cases=["r-granularity"], variants=["off"])
        corpus, _chunks = runner.corpus_hash()
        run = store.upsert_run(db, suite=plan.suite, evidence_dir=plan.evidence_dir, status="cancelled",
                               variants=["off"], rounds=1, budget_usd=1.0, protocol_version=plan.protocol_version,
                               cases_sha256=plan.cases_sha256, corpus_sha256=corpus,
                               source_sha256=runner.source_hashes(), git_commit="f" * 40,
                               notes=dict(protocol=plan.as_dict(), approval="用户批准 2026-11-23"))
        db.commit()
        assert runner.plan_from_run(reg, run, db).refusal is None
        run.notes = dict(run.notes, protocol=dict(plan.as_dict(), cases_sha256="0" * 64))
        db.commit()
        with pytest.raises(runner.Refused, match="哈希已变"):
            runner.plan_from_run(reg, run, db)
        moved = dict(plan.as_dict(), cells=[dict(plan.as_dict()["cells"][0], case_id="r-group-mean")])
        run.notes = dict(run.notes, protocol=dict(moved, cases_sha256=plan.cases_sha256))
        db.commit()
        with pytest.raises(runner.Refused, match="与冻结协议不一致"):
            runner.plan_from_run(reg, run, db)


# ---------------- 五、真实模式的花费账与续跑校验（假 provider，0 次真实请求） ----------------

class FakeTransport:
    """假 provider 传输层：只替换 `ChatOpenAI` 的网络往返。

    用量统计（`provider_usage`/`accumulate_usage`）、provider 事件落盘、Schema 校验与纠正重试、
    预算闸全走产品真代码；应答文本取自 `stub_llm` 的固定 JSON（已过后端校验），
    所以这一节能对的是跑批侧的账与闸，0 次真实请求、0 花费，教学质量证据仍只认真实批。
    """

    def __init__(self, *, fail_from=None, garble_first_teach=False, tokens=None):
        self.calls: list[dict] = []
        self.pending: dict = {}
        self.fail_from = fail_from
        self.garble_first_teach = garble_first_teach
        self.tokens = tokens if tokens is not None else dict(prompt_cache_hit_tokens=1000,
                                                             prompt_cache_miss_tokens=500,
                                                             prompt_tokens=1500, completion_tokens=200)

    def bind(self, **bindings):
        """`RealClient._invoke` 先 bind 再 invoke：绑定先挂在待发的那一格上。"""
        self.pending = bindings
        return self

    def invoke(self, messages):
        from app.agents.llm import StubClient

        bindings, self.pending = self.pending, {}
        system = str(messages[0]["content"])
        # 与 stub_llm 同一个判据：带 primary_domain 的那条 system 才是讲解，其余是规划与评分。
        teach = "AGENT:single" in system and "primary_domain" in system
        self.calls.append(dict(n=len(self.calls) + 1, teach=teach, bindings=bindings))
        index = self.calls[-1]["n"]
        if self.fail_from and index >= self.fail_from:
            raise ConnectionError("假 provider：请求已发出但连接断了")
        content = StubClient().chat(messages)
        if self.garble_first_teach and teach and not any(call.get("garbled") for call in self.calls):
            self.calls[-1]["garbled"] = True
            content = "这不是 JSON"
        return SimpleNamespace(content=content,
                               response_metadata={"token_usage": dict(self.tokens), "finish_reason": "stop"},
                               usage_metadata=None)


def _real_mode(monkeypatch, **kwargs) -> FakeTransport:
    """把真实模式的构造路径接到假传输上：`RealClient` 照建，`ChatOpenAI` 不建，网络一次不发。"""
    from app.agents import llm as llm_module
    from app.agents.llm import RealClient
    from app.agents.model_profile import normalize

    transport = FakeTransport(**kwargs)

    def init(self):
        self._model, self._effort = normalize(settings.llm_model, settings.llm_reasoning_effort)
        self._llm = transport

    monkeypatch.setattr(RealClient, "__init__", init)
    monkeypatch.setattr(llm_module, "_client", None)
    monkeypatch.setattr(settings, "llm_mode", "real")
    return transport


def _real_plan(reg, db, directory, *, cases, budget, **filters):
    plan = runner.make_plan(reg, "tiers-smoke", db, cases=list(cases), variants=["off"], budget=budget,
                            approval="用户批准 2026-11-23（测试：假 provider，0 次真实请求）",
                            evidence_dir=directory, **filters)
    assert plan.refusal is None and plan.preflight is False, plan.refusal
    return plan


def _ledger(directory: Path) -> list[dict]:
    return spend.read(Path(directory) / spend.LEDGER_NAME)


def test_resume_replans_the_same_batch_and_carries_its_cumulative_spend(reg, history, hub_db, tmp_path, app_client,
                                                                       teaching_on, monkeypatch):
    """同版本 + 预算内 → 可续跑；续跑先恢复同批累计花费，指标格数不重复计费。"""
    transport = _real_mode(monkeypatch)
    directory = tmp_path / "resume"
    with hub_db() as db:
        plan = _real_plan(reg, db, directory, cases=["r-granularity", "r-missing-mean"], budget=1.0)
        first = _harness(reg, plan, client=CutoffClient(app_client, fail_from=2, exception=ConnectionError))
        run = first.execute(db)
        spent_first, calls_first = run.spend_usd_peak, len(transport.calls)
        keep, retried = runner.resume_cells(db, run)
        resumed = runner.plan_from_run(reg, run, db)
        second = _harness(reg, resumed, client=app_client)
        repaired = second.execute(db, skip=keep)
        rows = _ledger(directory)
        notes, calls_total = repaired.notes, len(transport.calls)
        payload = report.run_report(db, reg, repaired)
    assert spent_first > 0 and calls_first > 0
    assert retried == ["r-missing-mean/off/R1"] and len(keep) == 1
    assert resumed.protocol_version == plan.protocol_version and resumed.budget_usd == plan.budget_usd
    assert [row["case"] for row in second.rows] == ["r-missing-mean"]  # 只补那一格
    # 累计：台账把两轮请求都留着，批次行写的是整批累计而不是本次这一段。
    assert len(rows) == calls_total > calls_first
    assert repaired.spend_usd_peak > spent_first
    assert repaired.spend_usd_peak == pytest.approx(sum(row["usd"]["peak"] for row in rows), abs=1e-12)
    assert notes["spend_ledger"]["restored_requests"] == calls_first
    assert notes["spend_ledger"]["restored_usd"]["peak"] == pytest.approx(spent_first, abs=1e-12)
    # 三方对账：数据库逐格 + 逐请求台账 + 批汇总互相对得上。
    assert notes["spend_reconciliation"]["consistent"] is True, notes["spend_reconciliation"]["problems"]
    assert notes["spend_reconciliation"]["requests"] == len(rows)
    assert notes["spend_reconciliation"]["usd_ledger"]["peak"] == pytest.approx(repaired.spend_usd_peak, abs=1e-12)
    # 报告把两类花费分列：整批累计（台账）与计入指标的逐格，两个口径不合并成一个数。
    text = "\n".join(payload["boundaries"])
    assert "整批累计" in text and "续跑不另起一份预算" in text
    assert "钱与分母两个口径不合并" in text and "三方对账一致" in text
    assert payload["run"]["spend_ledger"]["restored_requests"] == calls_first
    assert notes["spend_reconciliation"]["rerun_requests"] == 0  # 断在提交那一步，那一格一次请求都没发，没有废掉的钱


def test_reconciliation_tolerates_six_decimal_rounding_but_not_token_drift(tmp_path):
    """对账判的是用量，不是钱的小数位：`cost_usd` 每笔舍入到 6 位，逐请求相加与逐格相加天生差在 1e-6 量级。

    V1.6.0 真实批 60 格就报过"恒等式不成立（差 -0.000005）"——那是舍入噪声，不是钱不见了；
    反过来用量对不上必须红，因为那意味着两份证据不是同一次跑批。
    """
    from app.agents import model_profile

    profile = model_profile.require("deepseek-flash")

    def ledger_row(cell: str, *, hit: int, miss: int, out: int, skew: float) -> dict:
        price = profile.cost_usd(cache_hit=hit, cache_miss=miss, output=out)
        return dict(cell=cell, basis=spend.REPORTED,
                    usd=dict(offpeak=price["off_peak"] + skew, peak=price["peak"] + skew),
                    tokens=dict(cache_hit=hit, cache_miss=miss, output=out), prompt_hash="h" * 64)

    rows, items = [], []
    for index in range(6):
        cell = f"c{index}/off/R1"
        # 两次请求各自舍入（skew 故意不相消），库里那一格记的是合并后的用量。
        rows.append(ledger_row(cell, hit=12345, miss=6789, out=321, skew=5e-7))
        rows.append(ledger_row(cell, hit=5432, miss=98765, out=4321, skew=1e-7))
        items.append(dict(case_id=f"c{index}", variant="off", round_number=1, status="completed", provider_calls=2,
                          cache_hit_tokens=12345 + 5432, cache_miss_tokens=6789 + 98765, output_tokens=321 + 4321))
    quiet = spend.reconcile(rows, items=items, model="deepseek-flash", summary_usd=None)
    assert quiet["token_gap"] == dict.fromkeys(spend.TOKEN_KEYS, 0)
    assert max(abs(value) for value in quiet["money_gap"].values()) > spend.TOLERANCE  # 老容差一定会红
    assert quiet["balanced"] is True and quiet["problems"] == [], quiet["problems"]

    overdrawn = [{**item, "cache_miss_tokens": item["cache_miss_tokens"] + 1} if position == len(items) - 1 else item
                 for position, item in enumerate(items)]
    drifted = spend.reconcile(rows, items=overdrawn, model="deepseek-flash", summary_usd=None)
    assert drifted["balanced"] is False and drifted["token_gap"]["cache_miss"] == -1
    assert any("恒等式不成立" in problem and "cache_miss" in problem for problem in drifted["problems"]), \
        drifted["problems"]


def test_per_request_peak_gate_stops_issuing_and_resume_refuses_an_over_budget_batch(
        reg, history, hub_db, tmp_path, app_client, teaching_on, monkeypatch):
    """每次请求前按高峰价最坏情形再判一次：超了就不发；已经花超的批，续跑在任何请求之前拒绝。"""
    from app.agents import model_profile

    per_request_peak = model_profile.require("deepseek-flash").cost_usd(cache_hit=0, cache_miss=200_000,
                                                                        output=0)["peak"]
    big = dict(prompt_cache_hit_tokens=0, prompt_cache_miss_tokens=200_000, prompt_tokens=200_000,
               completion_tokens=0)
    transport = _real_mode(monkeypatch, tokens=big)
    directory = tmp_path / "peak-gate"
    with hub_db() as db:
        # 预算给到"一次大请求"的一半：规划那一步还发得出去，讲解那一步按高峰价预判就超了。
        plan = _real_plan(reg, db, directory, cases=["r-granularity"], budget=per_request_peak * 0.5)
        harness = _harness(reg, plan, client=app_client)
        run = harness.execute(db)
        rows = _ledger(directory)
        calls = len(transport.calls)
        items = db.scalars(select(EvalRunItem).where(EvalRunItem.run_id == run.id)).all()
        with pytest.raises(runner.Refused, match="已超过续跑预算"):
            runner.plan_from_run(reg, run, db)
        # 抬上限要抬过"已花累计"才放行：判的仍是整批累计，不是给续跑另开一份预算。
        runner.raise_budget(db, run, per_request_peak * 0.9, "用户 2026-11-24 追加但给少了")
        with pytest.raises(runner.Refused, match="已超过续跑预算"):
            runner.plan_from_run(reg, run, db)
        runner.raise_budget(db, run, per_request_peak * 50, "用户 2026-11-24 追加到够跑完")
        resumed = runner.plan_from_run(reg, run, db)
        assert resumed.budget_usd == pytest.approx(per_request_peak * 50)
        assert resumed.evidence_dir == plan.evidence_dir  # 追加批准接在同一包证据上
    assert calls == len(rows) == 1  # 只发出第一次请求，第二次一次都没多发
    assert rows[0]["slot"] == "single_prepare" and rows[0]["basis"] == "reported"
    assert run.spend_usd_peak == pytest.approx(per_request_peak)
    assert run.spend_usd_peak > plan.budget_usd
    assert harness.stop_reason and "预算闸门停批（请求之前）" in harness.stop_reason
    assert run.status == "cancelled" and len(harness.rows) == 1
    assert items[0].failure_class == "infra_error" and items[0].error_type == "OverBudget"
    assert "那次请求没有发出" in items[0].evidence["infra_note"]
    assert len(transport.calls) == calls  # 拒绝续跑也没有多发一次请求


def test_validation_retry_is_its_own_paid_request(reg, history, hub_db, tmp_path, app_client, teaching_on,
                                                  monkeypatch):
    """校验重试是第二次真实往返：指标里看不见，账上必须两次都算。"""
    transport = _real_mode(monkeypatch, garble_first_teach=True)
    directory = tmp_path / "retry"
    with hub_db() as db:
        plan = _real_plan(reg, db, directory, cases=["r-granularity"], budget=1.0)
        harness = _harness(reg, plan, client=app_client)
        run = harness.execute(db)
        rows = _ledger(directory)
        item = db.scalars(select(EvalRunItem).where(EvalRunItem.run_id == run.id)).all()[0]
    teach = [row for row in rows if row["slot"] == "single_teach"]
    assert len(teach) == 2 and [row["parse_attempt"] for row in teach] == [1, 2]
    assert harness.rows[0]["status"] == "completed"  # 纠正之后这轮照样成功
    rejected = harness.rows[0]["rejected"]
    assert len(rejected) >= 1 and rejected[0]["category"] == "json" and rejected[0]["event"] == "format_rejected"
    assert item.format_retry_calls == 1
    assert run.spend_usd_peak == pytest.approx(sum(row["usd"]["peak"] for row in rows), abs=1e-12)
    assert run.spend_usd_peak > sum(row["usd"]["peak"] for row in rows if row["slot"] != "single_teach")
    assert all(row["prompt_hash"] and row["turn_id"] for row in rows)  # 每次请求都能追回原始事件


def test_request_that_failed_after_being_issued_is_billed_not_free(reg, history, hub_db, tmp_path, app_client,
                                                                  teaching_on, monkeypatch):
    transport = _real_mode(monkeypatch, fail_from=2)
    directory = tmp_path / "failed"
    with hub_db() as db:
        plan = _real_plan(reg, db, directory, cases=["r-granularity"], budget=1.0)
        harness = _harness(reg, plan, client=app_client)
        run = harness.execute(db)
        rows = _ledger(directory)
        item = db.scalars(select(EvalRunItem).where(EvalRunItem.run_id == run.id)).all()[0]
    failed = [row for row in rows if row["event"] == "error"]
    assert len(failed) == 1 and len(transport.calls) == len(rows)
    # 产品侧这轮是失败（agent_error 留在分母里），但钱照样在账上，两边不互相掩护。
    assert (item.failure_class, item.status) == ("agent_error", "error"), item.evidence.get("infra_note")
    assert failed[0]["basis"] == "conservative" and failed[0]["tokens"] is None
    assert failed[0]["usd"]["peak"] > 0 and "ConnectionError" in failed[0]["error"]
    assert run.spend_usd_peak == pytest.approx(sum(row["usd"]["peak"] for row in rows), abs=1e-12)
    assert run.spend_usd_peak > 0 and harness.unknown_usage_events == 1
    assert run.notes["spend_reconciliation"]["balanced"] is True
    assert run.notes["spend_reconciliation"]["usd_conservative"]["peak"] > 0


def test_resume_refuses_before_any_request_when_the_frozen_version_or_evidence_drifts(
        reg, history, hub_db, tmp_path, app_client, teaching_on, monkeypatch):
    transport = _real_mode(monkeypatch)
    directory = tmp_path / "drift"
    ledger_path = directory / spend.LEDGER_NAME
    with hub_db() as db:
        plan = _real_plan(reg, db, directory, cases=["r-granularity"], budget=1.0)
        harness = _harness(reg, plan, client=app_client)
        run = harness.execute(db)
        assert run.spend_usd_peak > 0 and ledger_path.exists() and len(transport.calls) > 1
        assert runner.plan_from_run(reg, run, db).refusal is None  # 原样可续跑
        calls_before = len(transport.calls)
        notes, version = json.loads(json.dumps(run.notes)), run.protocol_version
        corpus, sources, spent = run.corpus_sha256, json.loads(json.dumps(run.source_sha256)), run.spend_usd_peak

        def attempt(mutate, expect):
            run.notes, run.protocol_version = notes, version
            run.corpus_sha256, run.source_sha256, run.spend_usd_peak = corpus, sources, spent
            mutate()
            db.commit()
            with pytest.raises(runner.Refused, match=expect):
                runner.plan_from_run(reg, run, db)
            assert len(transport.calls) == calls_before  # 拒绝发生在任何请求之前

        def protocol(**over):
            return lambda: setattr(run, "notes", dict(notes, protocol=dict(notes["protocol"], **over)))

        assert runner.verify_resume(run, runner.plan_from_run(reg, run, db), db) == []
        attempt(lambda: setattr(run, "notes", dict(notes, protocol={})), "没有冻结协议")
        attempt(protocol(expected_provider_params={}), "各档实际应发出的参数")
        attempt(protocol(rubric_sha256="0" * 64), "rubric 台账哈希已变")
        attempt(protocol(variants=["high"]), "变体/思考档位集合")
        attempt(protocol(model="deepseek-pro"), "模型")
        attempt(lambda: setattr(run, "protocol_version", "evalhub-000000"), "协议版本")
        attempt(lambda: setattr(run, "corpus_sha256", "0" * 64), "RAG 语料指纹已变")
        attempt(lambda: setattr(run, "source_sha256", {**sources, "backend/app/agents/single.py": "0" * 64}),
                "来源文件指纹已变")
        attempt(lambda: setattr(run, "source_sha256", {}), "缺 来源文件指纹")
        attempt(lambda: setattr(run, "spend_usd_peak", spent * 3), "台账缺了")
        text = ledger_path.read_text(encoding="utf-8")
        ledger_path.unlink()
        attempt(lambda: None, "没有逐请求台账")
        ledger_path.write_text(text, encoding="utf-8")
        assert len(transport.calls) == calls_before and _ledger(directory)


def test_ledger_guard_projects_the_next_request_and_never_prices_missing_usage_as_zero(tmp_path, monkeypatch):
    from app.agents import model_profile

    directory = tmp_path / "unit"
    (directory / "metrics").mkdir(parents=True)
    events = directory / "metrics" / "cache.jsonl"
    events.touch()  # 批内事件文件从空开始：mark() 要有位置可记
    monkeypatch.setattr(settings, "storage_dir", directory)
    profile = model_profile.require("deepseek-flash")
    reported = profile.cost_usd(cache_hit=1000, cache_miss=500, output=200)
    ledger = spend.Ledger(directory / spend.LEDGER_NAME, model="deepseek-flash",
                          per_call_usd=dict(offpeak=0.001, peak=0.002), budget_usd=0.003, llm_mode="real")

    def request(**event):
        mark = ledger.mark()
        with (directory / "metrics" / "cache.jsonl").open("a", encoding="utf-8") as stream:
            if event:
                stream.write(json.dumps(dict(layer="provider", **event), ensure_ascii=False) + "\n")
        return ledger.record(mark=mark, messages=[{"role": "system", "content": "x"}], bindings={},
                             model="deepseek-flash", effort="off")

    first = request(event="completed", prompt_hash="a" * 64, turn_id="t-1", slot="single_prepare",
                    cache_hit_tokens=1000, cache_miss_tokens=500, output_tokens=200)
    assert first["basis"] == "reported" and first["tokens"] == dict(cache_hit=1000, cache_miss=500, output=200)
    assert first["usd"]["peak"] == pytest.approx(reported["peak"], abs=1e-12)
    assert ledger.totals()[1] == pytest.approx(reported["peak"], abs=1e-12)
    ledger.guard()  # 已花 + 下一次最坏情形还在预算内
    second = request()  # 这次请求用量没上报
    assert second["basis"] == "conservative" and second["usd"]["peak"] == 0.002 and second["event"] == "unlogged"
    assert ledger.totals()[1] == pytest.approx(reported["peak"] + 0.002, abs=1e-12)
    with pytest.raises(spend.OverBudget, match="超过预算"):
        ledger.guard()
    assert ledger.blocked and "按均值补计" in ledger.blocked
    ledger.budget_usd = reported["peak"] + 0.002 + 0.002  # 放宽到预判也够
    ledger.guard()


def test_superseded_pass_is_billed_but_stays_out_of_the_cell_numbers(tmp_path):
    """重跑废掉的那次：钱付了（台账在），指标里只留最后一次通过的用量。"""
    from app.agents import model_profile

    profile = model_profile.require("deepseek-flash")
    one = dict(cache_hit=1000, cache_miss=500, output=200)
    price = profile.cost_usd(**one)

    def row(index, usd_peak, basis=spend.REPORTED, tokens=one):
        return dict(cell="r-granularity/off/R1", case_id="r-granularity", variant="off", round_number=1,
                    event="completed", turn_id=f"t-{index}", slot="single_teach", parse_attempt=1,
                    prompt_hash="a" * 64, basis=basis, tokens=tokens,
                    usd=dict(offpeak=usd_peak / 2, peak=usd_peak))

    rows = [row(1, price["peak"]), row(2, price["peak"]), row(3, 0.002, basis=spend.CONSERVATIVE, tokens=None)]
    items = [dict(case_id="r-granularity", variant="off", round_number=1, status="completed", provider_calls=1,
                  cache_hit_tokens=1000, cache_miss_tokens=500, output_tokens=200)]
    result = spend.reconcile(rows, items=items, model="deepseek-flash",
                             summary_usd=dict(offpeak=price["peak"] + 0.001, peak=2 * price["peak"] + 0.002))
    assert result["requests"] == 3 and result["reported"] == 2 and result["conservative"] == 1
    assert result["usd_cells"]["peak"] == pytest.approx(price["peak"], abs=1e-12)
    assert result["usd_discarded"]["peak"] == pytest.approx(price["peak"], abs=1e-12)
    assert result["usd_conservative"]["peak"] == pytest.approx(0.002, abs=1e-12)
    assert result["rerun_requests"] == 2 and result["per_cell"]["r-granularity/off/R1"]["requests"] == 3
    assert result["balanced"] and result["summary_matches"] and result["consistent"], result["problems"]
    # 库里那格的用量比台账多：两份证据不是同一次跑批，恒等式也不成立。
    doubled = [dict(items[0], cache_hit_tokens=2000, cache_miss_tokens=1000, output_tokens=400, provider_calls=2)]
    stale = spend.reconcile(rows[:1], items=doubled, model="deepseek-flash")
    assert not stale["balanced"] and any("不是同一次跑批" in text for text in stale["problems"])
    orphan = spend.reconcile([dict(rows[0], cell="r-other/off/R1")], items=items, model="deepseek-flash")
    assert any("库里没有对应的格" in text for text in orphan["problems"])
    untraceable = spend.reconcile([dict(rows[0], prompt_hash="")], items=items, model="deepseek-flash")
    assert any("prompt_hash" in text for text in untraceable["problems"])


# ---------------- 六、少样例臂：开关由配置切，注入由观测证 ----------------

def _fs_problems(reg, **over) -> list[str]:
    """只看探针 suite 自己的校验结论：注册表里其余用例的引用问题与这条无关。"""
    suite = dict(variant_kind="few_shot", variants=["on", "off"], rounds=1, cases=["r-granularity"],
                 requires={}, track_contract_fp=False)
    suite.update(over)
    probe = registry.Registry(cases=dict(reg.cases), suites=dict(reg.suites, fs_probe=suite))
    return [problem for problem in registry.validate(probe) if problem.startswith("suite fs_probe")]


def test_few_shot_kind_needs_both_arms_and_only_on_or_off(reg):
    assert _fs_problems(reg) == []
    assert "缺臂" in _fs_problems(reg, variants=["on"])[0]
    assert "不是 on/off" in _fs_problems(reg, variants=["on", "off", "high"])[0]
    # 同样叫 on/off 的检查点通道臂按 arm 的口径判：变体取值不许反过来决定 kind。
    assert [problem for problem in _fs_problems(reg, variant_kind="arm") if "少样例" in problem] == []


def test_few_shot_arms_the_product_setting_per_cell_and_gives_it_back_on_restore(reg, monkeypatch):
    monkeypatch.setattr(settings, "teaching_r_few_shot_enabled", True)
    plan = runner.Plan(suite="r-few-shot-ab", variant_kind="few_shot", variants=["on", "off"], rounds=2, cells=[],
                       planned_turns=0, model="deepseek-flash", llm_mode="stub", environment={}, mismatches=[],
                       estimated=None, evidence_dir="unused")
    harness = runner.Harness(plan, reg)
    on = harness.set_variant("on")
    assert settings.teaching_r_few_shot_enabled is True
    off = harness.set_variant("off")
    assert settings.teaching_r_few_shot_enabled is False
    # 示范是喂给模型的那段 prompt，两臂契约指纹必须分开：同一批里两臂同指纹就是有臂压根没切。
    assert on["fp"] != off["fp"]
    assert on["settings"]["teaching_r_few_shot_enabled"] is True
    assert off["settings"]["teaching_r_few_shot_enabled"] is False
    harness.restore()
    assert settings.teaching_r_few_shot_enabled is True


def _few_shot_row(reg, arm, ids, *, calls=1):
    events = [dict(enabled=arm == "on", example_ids=list(ids)) for _ in range(calls)]
    return _row(reg, few_shot=arm, diagnostics=dict(reply_chars=300, max_chars=900, over_budget=False,
                                                    claims_execution=False, material_kinds=["check"],
                                                    few_shot=dict(calls=calls, events=events,
                                                                  example_ids=sorted(set(ids)))))


def _injection_verdict(reg, row) -> list[tuple]:
    return [(met, note) for kind, met, _, note in checks.derive(row, {"expects": "check"})
            if kind == "few_shot_injected"]


def test_few_shot_injection_is_judged_from_observed_examples_not_from_the_arm_value(reg):
    assert _injection_verdict(reg, _few_shot_row(reg, "on", ["empty-filter"])) == [(True, "")]
    assert _injection_verdict(reg, _few_shot_row(reg, "off", [])) == [(True, "")]
    met, note = _injection_verdict(reg, _few_shot_row(reg, "on", []))[0]
    assert (met, "没带任何示范" in note) == (False, True)
    met, note = _injection_verdict(reg, _few_shot_row(reg, "off", ["empty-filter"]))[0]
    assert (met, "对照臂" in note) == (False, True)
    # 校验重试的每一次都是真喂给模型的一份 prompt：只第一次注上的 on 臂，第二次就是没有示范的那一份。
    mixed = _injection_verdict(reg, _few_shot_row(reg, "on", ["empty-filter"], calls=2))[0]
    assert mixed[0] is True
    row = _few_shot_row(reg, "on", ["empty-filter"], calls=2)
    row["diagnostics"]["few_shot"]["events"][1]["example_ids"] = []
    assert _injection_verdict(reg, row)[0][0] is False
    # 本轮没走 R 模块（或跑批侧故障格）没有观测事件：na，既不算过也不从分母里抹掉。
    naked = _row(reg, few_shot="on", diagnostics=dict(reply_chars=300, max_chars=900, over_budget=False,
                                                      claims_execution=False, material_kinds=["check"]))
    met, note = _injection_verdict(reg, naked)[0]
    assert (met, "判不了" in note) == (None, True)
    # 已归档的四批行里没有这个键：一条检查项都不许多出来，历史数字不会被新口径重判。
    assert "few_shot_injected" not in _verdicts(_row(reg))


def test_new_check_kinds_are_aligned_before_writing_not_after(hub_db):
    from sqlalchemy import text

    assert store.missing_check_kinds() == []
    # 模拟真实的老库：约束还是加 kind 之前那一版——表里的行本来就在它范围内，加得回去。
    stale = "check (" + " or ".join(f"kind = '{kind}'" for kind in checks.KNOWN_KINDS
                                    if kind != "few_shot_injected") + ")"
    with store.engine().begin() as conn:
        conn.execute(text("alter table eval_checks drop constraint ck_eval_check_kind"))
        conn.execute(text(f"alter table eval_checks add constraint ck_eval_check_kind {stale}"))
    assert store.missing_check_kinds() == ["few_shot_injected"]
    assert store.align_check_kinds() == "约束已对齐"
    assert store.missing_check_kinds() == []
    assert store.align_check_kinds() == "已一致"
