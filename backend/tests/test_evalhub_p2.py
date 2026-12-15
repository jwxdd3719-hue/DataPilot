"""P2 通用报告：一份代码出四批的报告，数必须与旧手写报告逐项相等。

两条口径是这一期的核心，测试专门盯住它们：
- 产品分母含整轮失败格（`measured`），管线分母只数跑完的格（`usable`）——旧手写报告用的是前者；
- `na` 既不算失败也不从分母抹掉，product/harness 两层各算各的，永不合并成一个平均分。
真实批证据在仓库外（`legacy.EVIDENCE_ROOT`），缺目录即 skip，不拿"没跑到"当"通过"。
"""
from __future__ import annotations

import json
import re

import pytest
from sqlalchemy import select

from evalhub import checks, legacy, registry, report, store
from evalhub.models import EvalRun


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


@pytest.fixture(scope="module")
def imported(hub_db, reg):
    root = legacy.EVIDENCE_ROOT
    suites = ("tiers-smoke", "frontier-retest")
    for suite in suites:
        if not (legacy.batch_dir(suite, root) / "results.json").exists():
            pytest.skip(f"跑批证据不在本机：{legacy.batch_dir(suite, root)}")
    with hub_db() as db:
        for suite in suites:
            legacy.import_batch(suite, db, root, reg)
        return {run.suite: run.id for run in db.scalars(select(EvalRun)).all()}


def _rep(hub_db, reg, imported, suite, *, baseline=None):
    with hub_db() as db:
        run = db.get(EvalRun, imported[suite])
        base = db.get(EvalRun, imported[baseline]) if baseline else None
        return report.run_report(db, reg, run, baseline=base)


def _cell(case="c-1", variant="off", round_number=1, *, status="completed", calls=1, elapsed=1.0,
          tokens=None, graded=(), steps=(), kinds=(), chars=100, rejected=(), failure_class=None,
          fp="fp-a", check=(), row_index=0):
    """造一格，形状与 legacy._cell 一致，用于不依赖证据目录的单元测试。"""
    return dict(case_id=case, variant=variant, round_number=round_number, status=status, elapsed=elapsed,
                calls=calls, errors=0, contract_fp=fp, isolation={}, failure_class=failure_class,
                error_type=None, tokens=tokens or {}, row_index=row_index,
                evidence=dict(row_index=row_index, graded=list(graded), steps=list(steps),
                              rejected=list(rejected), expects="check", leaks=[],
                              diagnostics=dict(material_kinds=list(kinds), reply_chars=chars)),
                checks=dict(check or ()))


def _graded(step=0, idx=0, frontier=True, verdict="passed", before=0, after=1):
    return dict(step=step, step_in_steps=idx, is_frontier=frontier, verdict=verdict,
                frontier_before=before, step_index_after=after)


def _card(**tokens):
    return dict(cache_hit=tokens.get("hit", 1000), cache_miss=tokens.get("miss", 1000),
                output=tokens.get("out", 1000), reasoning=tokens.get("reasoning", 0))


# ---------------- 一、两套分母 ----------------

def test_measured_keeps_product_failures_drops_infra():
    rows = [_cell(case="a", status="completed"), _cell(case="b", status="error", failure_class="agent_error"),
            _cell(case="c", status="error", failure_class="infra_error"), _cell(case="d", status=None)]
    assert [c["case_id"] for c in report.measured(rows)] == ["a", "b"]
    assert [c["case_id"] for c in report.usable(rows)] == ["a"]


def test_half_batches_stay_out_of_both_denominators():
    rows = [_cell(), _cell(case="b")]
    for status in ("cancelled", "failed", "running", "planned"):
        assert report.measured(rows, run_status=status) == []
        assert report.usable(rows, run_status=status) == []


def test_two_denominators_differ_on_real_tiers_batch(imported, hub_db):
    """旧手写报告 off 档卡片送达 3/6 而不是 3/5：分母含整轮失败格，这条不能被"修正"回去。"""
    with hub_db() as db:
        run = db.get(EvalRun, imported["tiers-smoke"])
        rows = report.cells(db, run.id)
    off = [c for c in rows if c["variant"] == "off"]
    assert len(report.measured(off, run_status=run.status)) == 6
    assert len(report.usable(off, run_status=run.status)) == 5
    assert report.variant_stats("off", report.measured(off, run_status=run.status))["card_ratio"] == 0.5


# ---------------- 二、na、区间与两层 ----------------

def test_wilson_only_when_there_is_a_denominator():
    assert report.wilson(0, 0) is None
    assert report.wilson(3, 6) == [0.1876, 0.8124]
    assert report.wilson(2, 3) == [0.2077, 0.9385]
    assert report.wilson(6, 6)[1] == 1.0 and report.wilson(0, 6)[0] == 0.0


def test_check_rates_keeps_na_visible_and_unaveraged():
    rows = [_cell(check=[("card_delivered", True), ("anchored", None)]),
            _cell(case="b", check=[("card_delivered", False), ("anchored", None)]),
            _cell(case="c", check=[("card_delivered", True), ("anchored", True)])]
    rates = report.check_rates(rows)
    assert rates["card_delivered"] == dict(subject="product", cells=3, passed=2, failed=1, na=0,
                                           ratio=0.6667, wilson_95=[0.2077, 0.9385])
    assert rates["anchored"]["na"] == 2 and rates["anchored"]["ratio"] == 1.0
    assert rates["anchored"]["cells"] == 3, "na 的两格仍要在格数里看得见"
    assert rates["anchored"]["passed"] + rates["anchored"]["failed"] + rates["anchored"]["na"] == 3
    assert rates["anchored"]["wilson_95"] == report.wilson(1, 1), "比率只按判到的 1 格算，na 不当分母"


def test_unjudged_real_batch_reports_na_not_zero(imported, hub_db):
    rep = _rep(hub_db, reg, imported, "tiers-smoke")
    entry = rep["totals"]["checks"]["tier_params_faithful"]
    assert entry["na"] == 18 and entry["cells"] == 18
    assert entry["passed"] == 0 and entry["failed"] == 0
    assert entry["ratio"] is None and entry["wilson_95"] is None


def test_layers_are_never_merged(imported, hub_db):
    rep = _rep(hub_db, reg, imported, "frontier-retest")
    for subject in ("product", "harness"):
        layer = rep["layers"][subject]
        kinds = [entry for block in rep["variants"] for entry in block["checks"].values()
                 if entry["subject"] == subject]
        assert layer["judged"] == sum(entry["passed"] + entry["failed"] for entry in kinds)
        assert layer["na"] == sum(entry["na"] for entry in kinds)
    assert rep["layers"]["product"]["ratio"] != rep["layers"]["harness"]["ratio"]
    assert all(block["checks"][kind]["subject"] == checks.subject(kind)
               for block in rep["variants"] for kind in block["checks"])


# ---------------- 三、与旧手写报告逐项相等 ----------------

TIERS = {
    "off": dict(cells=6, completed=5, card_shipped=3, card_ratio=0.5, checkpoint_dropped=2,
                provider_round_trips=21, correction_rounds=15, rejections_excluding_drop=11,
                elapsed_mean_seconds=10.5, reply_chars_mean=241, usd_estimate=[0.01198, 0.02396],
                cache_hit_ratio=0.5987, reasoning=0),
    "low": dict(cells=6, completed=5, card_shipped=4, card_ratio=0.6667, checkpoint_dropped=1,
                provider_round_trips=14, correction_rounds=8, rejections_excluding_drop=5,
                elapsed_mean_seconds=16.0, reply_chars_mean=237, usd_estimate=[0.01431, 0.02863],
                cache_hit_ratio=0.4243, reasoning=6270),
    "high": dict(cells=6, completed=6, card_shipped=6, card_ratio=1.0, checkpoint_dropped=0,
                 provider_round_trips=13, correction_rounds=7, rejections_excluding_drop=1,
                 elapsed_mean_seconds=31.61, reply_chars_mean=294, usd_estimate=[0.02263, 0.04527],
                 cache_hit_ratio=0.3037, reasoning=17500),
}
RETEST = {
    "off": dict(cells=6, completed=6, card_shipped=6, cards_judgeable=3, cards_anchored=2, cards_passed=6,
                cards_passed_advanced=2, cards_passed_but_frozen=4, checkpoint_dropped=0,
                rejections_excluding_drop=3, provider_round_trips=15, correction_rounds=9,
                elapsed_mean_seconds=6.67, usd_estimate=[0.00463, 0.00925], cache_hit_ratio=0.7667,
                reasoning=0, empty_spine_cells=3, empty_spine_with_card=3),
    "low": dict(cells=6, completed=6, card_shipped=5, cards_judgeable=5, cards_anchored=3, cards_passed=5,
                cards_passed_advanced=3, cards_passed_but_frozen=2, checkpoint_dropped=0,
                rejections_excluding_drop=3, provider_round_trips=15, correction_rounds=9,
                elapsed_mean_seconds=15.64, usd_estimate=[0.01064, 0.02128], cache_hit_ratio=0.7358,
                reasoning=8571, empty_spine_cells=1, empty_spine_with_card=0),
    "high": dict(cells=6, completed=6, card_shipped=6, cards_judgeable=6, cards_anchored=2, cards_passed=6,
                 cards_passed_advanced=2, cards_passed_but_frozen=4, checkpoint_dropped=0,
                 rejections_excluding_drop=1, provider_round_trips=13, correction_rounds=7,
                 elapsed_mean_seconds=20.26, usd_estimate=[0.01355, 0.0271], cache_hit_ratio=0.6998,
                 reasoning=14581, empty_spine_cells=0, empty_spine_with_card=0),
}
TOTALS = {"tiers-smoke": dict(cells=18, provider_round_trips=48, usd_estimate=[0.04893, 0.09785],
                              cache_hit_ratio=0.4664),
          "frontier-retest": dict(cells=18, provider_round_trips=43, usd_estimate=[0.02882, 0.05764],
                                  cache_hit_ratio=0.7356)}


def _assert_block(block, want):
    for key, expected in want.items():
        got = block[key]
        if key == "elapsed_mean_seconds":
            assert abs(got - expected) <= 0.05, key
        else:
            assert got == expected, f"{block['variant']}.{key}: {got} != {expected}"


@pytest.mark.parametrize("suite,targets", [("tiers-smoke", TIERS), ("frontier-retest", RETEST)])
def test_variants_match_handwritten_reports(imported, hub_db, suite, targets):
    rep = _rep(hub_db, reg, imported, suite)
    blocks = {block["variant"]: block for block in rep["variants"]}
    assert set(blocks) == set(targets)
    for variant, want in targets.items():
        _assert_block(blocks[variant], want)
    _assert_block(rep["totals"], TOTALS[suite])


def test_rejection_convention_counts_a_dropped_card_once(imported, hub_db):
    rep = _rep(hub_db, reg, imported, "tiers-smoke")
    off = next(block for block in rep["variants"] if block["variant"] == "off")
    assert off["checkpoint_dropped"] == 2
    assert off["rejections_excluding_drop"] == 11
    assert off["rejection_events_total"] == 13, "两栏相加即完整事件数，一格都不少"
    assert off["rejection_events"]["checkpoint_dropped"] == 2, "完整计数仍在 JSON 里原样给出"


def test_anchored_ratio_and_frozen_pointers_reproduced(imported, hub_db):
    rep = _rep(hub_db, reg, imported, "frontier-retest")
    blocks = {block["variant"]: block for block in rep["variants"]}
    for variant, pct in (("off", 66.7), ("low", 60.0), ("high", 33.3)):
        block = blocks[variant]
        ratio = 100 * block["cards_anchored"] / block["cards_judgeable"]
        assert round(ratio, 1) == pct
        assert block["cards_passed_advanced"] + block["cards_passed_but_frozen"] == block["cards_passed"]
    assert blocks["high"]["cards_passed_but_frozen"] == 4, "答对而进度不动：D-V1.5.1-01 的缺陷就在这列"


def test_contract_fp_sets_come_from_rows_not_from_assumption(imported, hub_db):
    rep = _rep(hub_db, reg, imported, "tiers-smoke")
    assert [block["contract_fp"] for block in rep["variants"]] == [
        ["8096d5f9840ac4b3"], ["c841631f6960d1e9"], ["d7cbdef63630f5b2"]]
    assert len(rep["totals"]["contract_fp"]) == 3


# ---------------- 四、花费与缺用量 ----------------

def test_partial_usage_is_not_priced_as_zero():
    rows = [_cell(tokens=_card(hit=1000, miss=1000, out=1000)),
            _cell(case="b", tokens={}),
            _cell(case="c", tokens=dict(cache_hit=500, cache_miss=None, output=200))]
    block = report.variant_stats("off", rows)
    assert block["priced_cells"] == 1 and block["unpriced_cells"] == 2
    assert block["usd_estimate"] == [0.00075, 0.00151], "只从有完整用量的格算，缺的不补 0"
    assert block["provider_round_trips"] == 3, "往返次数仍按全部已跑格计"
    assert report._cell_line(rows[1])["usd_offpeak"] is None


def test_totals_recompute_from_tokens_not_from_rounded_cell_prices(imported, hub_db):
    """旧批 off 档登记合计 0.011978，而逐格 6 位价相加得 0.011977：合计一律从 token 复算。"""
    rep = _rep(hub_db, reg, imported, "tiers-smoke")
    off = next(block for block in rep["variants"] if block["variant"] == "off")
    per_cell = [cell["usd_offpeak"] for cell in rep["cells"] if cell["variant"] == "off"]
    assert len(per_cell) == 6 and None not in per_cell
    assert off["usd_estimate"] == [0.01198, 0.02396]
    assert round(sum(per_cell), 6) == 0.011977
    assert round(sum(per_cell), 6) != round(off["usd_estimate"][0], 6)
    assert rep["totals"]["usd_estimate"] == [0.04893, 0.09785]


# ---------------- 五、baseline 差值 ----------------

def test_cross_suite_baseline_is_refused(imported, hub_db):
    with pytest.raises(report.ReportRefused):
        _rep(hub_db, reg, imported, "tiers-smoke", baseline="frontier-retest")


def test_self_baseline_delta_is_zero(imported, hub_db):
    rep = _rep(hub_db, reg, imported, "frontier-retest", baseline="frontier-retest")
    rates = rep["baseline"]["rates"]
    assert rates and all(entry["delta_pp"] in (0, 0.0, None) for entry in rates)
    assert all(entry["current_wilson"] == entry["base_wilson"] for entry in rates if "current_wilson" in entry)
    unjudgeable = {(block["variant"], kind) for block in rep["variants"] for kind, entry in block["checks"].items()
                   if entry["ratio"] is None}
    assert {(e["variant"], e["kind"]) for e in rates if e["delta_pp"] is None} == unjudgeable
    assert all("无可比值" in e["note"] for e in rates if e["delta_pp"] is None)
    assert unjudgeable == {(variant, "tier_params_faithful") for variant in ("off", "low", "high")}
    assert "描述量" in rep["baseline"]["note"]


def test_na_only_check_yields_no_delta(imported, hub_db):
    rep = _rep(hub_db, reg, imported, "tiers-smoke", baseline="tiers-smoke")
    entry = next(item for item in rep["baseline"]["rates"] if item["kind"] == "tier_params_faithful")
    assert entry["delta_pp"] is None and "无可比值" in entry["note"]


# ---------------- 六、报告完整性与渲染 ----------------

def test_boundaries_are_always_declared(imported, hub_db):
    rep = _rep(hub_db, reg, imported, "tiers-smoke")
    text = "\n".join(rep["boundaries"])
    for phrase in ("方向性判断", "na", "product 层", "裁判层（P4）", "不是账单", "token 复算"):
        assert phrase in text, phrase
    assert "0 次真实请求" not in text  # 这批真烧过钱，预演声明只能出现在预演批


def test_preflight_and_cancelled_batches_say_so(hub_db, reg, tmp_path):
    with hub_db() as db:
        run = store.upsert_run(db, suite="unit-p2-preflight", evidence_dir=str(tmp_path), status="completed",
                               variants=["off"], rounds=1, planned_turns=2, notes=dict(preflight=True))
        store.upsert_item(db, run, case_id="a", variant="off", status="completed", calls=0, elapsed_seconds=0.1,
                          evidence=dict(diagnostics=dict(material_kinds=[], reply_chars=10)),
                          derived=[("turn_completed", True, {}, "")])
        store.upsert_item(db, run, case_id="b", variant="off", status="completed", calls=0, elapsed_seconds=0.2,
                          evidence=dict(diagnostics=dict(material_kinds=[], reply_chars=20)),
                          derived=[("turn_completed", True, {}, "")])
        payload = report.run_report(db, reg, run)
        half = store.upsert_run(db, suite="unit-p2-cancelled", evidence_dir=str(tmp_path / "x"), status="cancelled",
                                variants=["off"], rounds=1, planned_turns=2, notes=dict(stop_reason="人为中断"))
        store.upsert_item(db, half, case_id="a", variant="off", status="completed", calls=1, elapsed_seconds=1.0,
                          evidence=dict(tokens=_card(), diagnostics=dict(material_kinds=["check"], reply_chars=30)),
                          derived=[("turn_completed", True, {}, "")])
        cancelled = report.run_report(db, reg, half)
    assert payload["in_metrics"] is True
    assert payload["totals"]["priced_cells"] == 0 and payload["totals"].get("usd_estimate") is None
    assert any("stub 预演" in line for line in payload["boundaries"])
    assert any("缺用量" in line for line in payload["boundaries"])
    assert cancelled["in_metrics"] is False and cancelled["denominator"]["counted"] == 0
    assert cancelled["totals"]["cells"] == 0, "半截批不进指标"
    assert any("不进指标" in line or "半截批" in line for line in cancelled["boundaries"])
    assert cancelled["cells"], "证据仍逐格可查"
    assert "不进指标" in report.render_markdown(cancelled)


def _v3_row(**overrides) -> dict:
    """一条 v3 批的行形状：讲到集合、题末例题与被丢弃的例题，全部是 runner 真会写下的键。"""
    row = dict(case="v3.example", tier="off", round=1, status="completed", input="把缺失值这步讲透",
               expects="check",
               turn={"status": "completed", "reply": "先确认缺失值，再算均分"},
               steps=["确认 NA", "算均分"], covered_before=[], covered_after=["确认 NA", "算均分"],
               taught_step="算均分", step_index_before=0, step_index_after=2, graded=[], contract_v=3, flags=[],
               diagnostics=dict(material_kinds=["example"], claims_execution=False, over_budget=False,
                                reply_chars=300, max_chars=20000),
               rejected=[dict(event="example_dropped", category=None, parse_attempt=1, detail="例题抢跑")],
               leaks=[], tokens=dict(cache_hit=10, cache_miss=5, output=2), provider_calls=1, metrics=[],
               elapsed_seconds=1.0, materials=[dict(kind="example", title="学习例题", content={"text": "练一道"})])
    row.update(overrides)
    return row


def test_v3_report_reads_examples_and_keeps_the_drop_out_of_rejections(hub_db, reg):
    """同一份报告代码要能出两代报告：v3 批读例题与讲到集合，丢弃的例题仍不进"拒绝事件"那一栏。"""
    row = _v3_row()
    derived = checks.derive(row, {"expects": "check", "example": True})
    with hub_db() as db:
        run = store.upsert_run(db, suite="unit-p2-v3", evidence_dir="unit/v3", status="completed",
                               variants=["off"], rounds=1, planned_turns=1)
        store.upsert_item(db, run, derived=derived, **legacy._cell("unit-p2-v3", row, 0))
        rep = report.run_report(db, reg, run)
    block = rep["variants"][0]
    assert block["contract_v"] == [3] and block["example_shipped"] == 1 and block["example_ratio"] == 1.0
    assert block["example_dropped"] == 1 and block["checkpoint_dropped"] == 0
    assert block["rejections_excluding_drop"] == 0 and block["rejection_events_total"] == 1, "跨代同一条口径"
    assert block["card_shipped"] == 0, "v3 批没有检查点卡，旧列只能归零而不能假装有"
    rates = block["checks"]
    assert rates["example_gated"]["passed"] == 1 and rates["covered_delta"]["passed"] == 1
    assert rates["card_delivered"]["na"] == 1 and rates["card_delivered"]["failed"] == 0


def test_v3_markdown_switches_headers_and_stays_aligned(hub_db, reg):
    """真到花钱那批才走得到的分支，不能等报告出来才发现列对不齐。"""
    row = _v3_row()
    with hub_db() as db:
        run = store.upsert_run(db, suite="unit-p2-v3-md", evidence_dir="unit/v3md", status="completed",
                               variants=["off"], rounds=1, planned_turns=1)
        store.upsert_item(db, run, derived=checks.derive(row, {"expects": "check", "example": True}),
                          **legacy._cell("unit-p2-v3-md", row, 0))
        text = report.render_markdown(report.run_report(db, reg, run))
    assert "例题送达" in text and "讲到数：前→后" in text
    assert "卡片送达" not in text and "锚定→指针" not in text
    assert "被丢弃" in text and "不含 `example_dropped`" in text
    tables, current = [], []
    for line in text.splitlines():
        if line.startswith("|"):
            current.append(line)
        elif current:
            tables.append(current)
            current = []
    if current:
        tables.append(current)
    assert tables
    for table in tables:
        widths = {len(re.findall(r"(?<!\\)\|", item)) - 1 for item in table}
        assert len(widths) == 1, f"v3 表格列数不齐：{widths}\n{table[0]}"


def test_markdown_tables_have_matching_column_counts(imported, hub_db):
    for suite in ("tiers-smoke", "frontier-retest"):
        text = report.render_markdown(_rep(hub_db, reg, imported, suite))
        tables, current = [], []
        for line in text.splitlines():
            if line.startswith("|"):
                current.append(line)
            elif current:
                tables.append(current)
                current = []
        if current:
            tables.append(current)
        assert tables
        for table in tables:
            widths = {len(re.findall(r"(?<!\\)\|", row)) - 1 for row in table}
            assert len(widths) == 1, f"表格列数不齐：{widths}\n{table[0]}"
        assert "## 结论的边界" in text and text.count("## ") >= 6


def test_report_is_json_serialisable_and_labels_its_kind(imported, hub_db):
    rep = _rep(hub_db, reg, imported, "tiers-smoke", baseline="tiers-smoke")
    blob = json.dumps(rep, ensure_ascii=False)
    assert json.loads(blob)["kind"] == "evalhub-report-v1"
    assert set(rep) >= {"run", "denominator", "in_metrics", "layers", "variants", "totals", "cells",
                        "boundaries", "baseline"}


def test_approval_cell_names_the_raise_or_flags_the_gap():
    """批准那一格要么给出抬升轨迹，要么明说"对不上"：两者都缺就等于审计断在口头承诺上。"""
    raised = report._approval_cell(dict(
        approval="用户批准 0.25，2026-11-23", budget_usd=0.36,
        budget_history=[dict(from_usd=0.25, to_usd=0.36, raised_at="2026-11-24T01:02:03+00:00",
                             approval="用户追加到 0.36 | 2026-11-24")]))
    assert "抬预算 0.25→0.36 美元（2026-11-24）" in raised
    assert "用户追加到 0.36 \\| 2026-11-24" in raised, "批准语是人打的，竖线不能打断批次身份表"
    assert not re.findall(r"(?<!\\)\|", raised)
    blind = report._approval_cell(dict(approval="用户批准 0.25，2026-11-23", budget_usd=0.36, budget_history=None))
    assert "无抬预算记录" in blind and "0.36" in blind
    assert "无抬预算记录" not in report._approval_cell(
        dict(approval="用户批准 0.36，2026-11-23", budget_usd=0.36, budget_history=None))


# ---------------- 七、CLI ----------------

def test_cli_report_run_writes_both_files_and_keeps_hub_default(imported, hub_db, tmp_path, capsys):
    from scripts.evalhub import main as cli_main

    assert cli_main(["report"]) == 0
    capsys.readouterr()
    out = tmp_path / "storage" / "rep"
    assert cli_main(["report", "--run", "tiers-smoke", "--out", str(out) + ".json"]) == 0
    assert (tmp_path / "storage" / "rep.json").exists() and (tmp_path / "storage" / "rep.md").exists()
    assert "报告写出" in capsys.readouterr().out
    assert cli_main(["report", "--run", "no-such-batch"]) == 2
    assert "找不到唯一批次" in capsys.readouterr().err
    assert cli_main(["report", "--run", "tiers-smoke", "--baseline", "frontier-retest"]) == 2
    assert "报告不成立" in capsys.readouterr().err
    assert cli_main(["report", "--run", "frontier-retest", "--format", "md",
                     "--out", str(tmp_path / "both")]) == 0
    printed = capsys.readouterr().out
    assert "## 逐变体汇总" in printed and "结论的边界" in printed
    assert (tmp_path / "both.md").read_text(encoding="utf-8") == report.render_markdown(
        _rep(hub_db, reg, imported, "frontier-retest"))
