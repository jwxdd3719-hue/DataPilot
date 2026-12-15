"""P0 单元测试：注册表校验、程序判定的 na/fail 分界、幂等落库、复算对账。

跑批证据在仓库外（`legacy.EVIDENCE_ROOT`），所以复算回归只在证据在场时跑，缺目录就 skip，
不拿"没跑到"当"通过"。
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
from sqlalchemy import select

from evalhub import checks, legacy, registry, report, store
from evalhub.models import EvalCheck, EvalRun, EvalRunItem


@pytest.fixture(scope="module")
def hub_db():
    """evalhub 六张表：只在本模块内建，退出即删，不影响 app 表与测试库外的数据。"""
    store.reset_engine()
    store.init_db()
    assert set(store.existing_tables()) == set(store.TABLES)
    yield store.session
    store.drop_db()
    store.reset_engine()


# ---------------- 一、用例注册表 ----------------

def test_recycled_registry_is_clean():
    reg = registry.load()
    assert reg.problems == []
    by_file = {}
    for case in reg.cases.values():
        by_file.setdefault(case["_file"], []).append(case)
    assert len(by_file["cases/checkpoint.json"]) == 10
    assert len(by_file["cases/teaching_ab.json"]) == 19
    assert len(by_file["cases/r_few_shot_ab.json"]) == 15
    assert set(reg.suites) == {"checkpoint-smoke", "tiers-smoke", "frontier-retest", "architecture-ab", "r-few-shot-ab"}
    assert len(reg.file_hashes) == 5


def test_few_shot_suite_registration_is_its_own_pair():
    """登记值本身抄自 $0 独立探针（work/probe_few_shot_fp.py --verify），测试不复抄数字，只要求它可分辨、可复现。

    requires 必须钉住"进契约指纹但不是本批变量"的每一项：少钉一项，登记指纹就只是碰巧对得上，
    跑到中途 contract_stable 才变红，钱已经花了。
    """
    from app.agents import contract_stamp

    reg = registry.load()
    suite = reg.suites["r-few-shot-ab"]
    assert suite["variant_kind"] == "few_shot" and suite["variants"] == ["off", "on"] and suite["rounds"] == 2
    assert suite["track_contract_fp"] and not suite.get("expected_provider_params")
    fps = suite["expected_contract_fp"]
    assert set(fps) == {"off", "on"}, fps
    hex16 = re.compile("[0-9a-f]+\\Z")
    assert [value for value in fps.values() if len(value) != 16 or not hex16.match(value)] == [], fps
    assert fps["off"] != fps["on"], "两臂指纹相同说明开关没进契约，A/B 无从分辨"
    must_pin = set(contract_stamp.settings_view()) - {"teaching_r_few_shot_enabled", "llm_mode"}
    missing = sorted(must_pin - set(suite["requires"]))
    assert not missing, f"suite requires 少钉了进指纹的开关 {missing}"


def test_badcase_ledger_dispositions_are_all_decided():
    reg = registry.load()
    assert sorted(reg.rubrics) == [f"BC-{index:02d}" for index in range(1, 7)]
    for rid, item in reg.rubrics.items():
        disposition = item["disposition"]
        assert disposition["status"] in registry.DISPOSITIONS
        assert str(disposition.get("note", "")).strip()
        assert disposition.get("case_ids"), rid
        for case_id in disposition["case_ids"]:
            assert case_id in reg.cases, f"{rid} 的去向指向不存在的用例 {case_id}"


def test_expected_fp_comes_from_registry_not_from_rows():
    reg = registry.load()
    for tier in ("off", "low", "high"):
        assert registry.expected_fp(reg, "tiers-smoke", tier)
        assert registry.expected_fp(reg, "frontier-retest", tier)
    for arm in ("on", "off"):
        assert registry.expected_fp(reg, "checkpoint-smoke", arm)
    assert registry.expected_fp(reg, "architecture-ab", "multi") is None
    assert reg.suites["architecture-ab"]["track_contract_fp"] is False


def test_suite_cells_expands_sequences_in_order():
    reg = registry.load()
    suite = reg.suites["architecture-ab"]
    cells = registry.suite_cells(reg, "architecture-ab")
    scenario = next(iter(suite["sequences"]))
    ids = suite["sequences"][scenario]
    first_block = [c for c in cells if c["sequence"] == scenario and c["variant"] == "multi" and c["round_number"] == 1]
    assert [c["case_id"] for c in first_block] == ids
    assert [c["position"] for c in first_block] == list(range(1, len(ids) + 1))
    assert len(cells) == sum(len(v) for v in suite["sequences"].values()) * len(suite["variants"]) * suite["rounds"]


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _unknown_kind(root: Path) -> None:
    path = root / "cases/checkpoint.json"
    payload = _read(path)
    payload["cases"][0]["checks"].append("smells_like_teaching")
    _write(path, payload)


def _missing_desensitized_by(root: Path) -> None:
    path = root / "cases/checkpoint.json"
    payload = _read(path)
    payload["cases"][0]["provenance"] = "desensitized"
    payload["cases"][0]["desensitized_by"] = ""
    _write(path, payload)


def _dangling_suite_ref(root: Path) -> None:
    path = root / "suites.json"
    payload = _read(path)
    payload["suites"]["checkpoint-smoke"]["cases"].append("no.such.case")
    _write(path, payload)


def _fp_missing_for_variant(root: Path) -> None:
    path = root / "suites.json"
    payload = _read(path)
    del payload["suites"]["tiers-smoke"]["expected_contract_fp"]["low"]
    _write(path, payload)


def _undecided_disposition(root: Path) -> None:
    path = root / "rubrics.json"
    payload = _read(path)
    payload["items"][0]["disposition"]["status"] = "以后再说"
    _write(path, payload)


def _ledger_drift(root: Path) -> None:
    path = root / "rubrics.json"
    payload = _read(path)
    payload["items"][0]["input"] += "（这里偷偷改了一个字）"
    _write(path, payload)


def _orphan_case(root: Path) -> None:
    path = root / "cases/checkpoint.json"
    payload = _read(path)
    orphan = dict(payload["cases"][0], id="orphan.not-in-any-suite")
    payload["cases"].append(orphan)
    _write(path, payload)


@pytest.mark.parametrize("mutate,expected", [
    (_unknown_kind, "不在 KNOWN_KINDS"),
    (_missing_desensitized_by, "脱敏题必须写 desensitized_by"),
    (_dangling_suite_ref, "引用不存在的用例"),
    (_fp_missing_for_variant, "缺 expected_contract_fp"),
    (_undecided_disposition, "去向未定"),
    (_ledger_drift, "与台账不一致"),
    (_orphan_case, "没有被任何 suite 引用"),
])
def test_registry_rejects_drifted_files(tmp_path, mutate, expected):
    root = tmp_path / "evals"
    shutil.copytree(registry.EVALS_DIR, root)
    mutate(root)
    problems = registry.load(root).problems
    assert any(expected in problem for problem in problems), problems


# ---------------- 二、程序判定：na 不等于 fail ----------------

def _row(**overrides) -> dict:
    row = dict(
        turn={"status": "completed", "reply": "先确认缺失值，再算均分"},
        graded=[dict(step="确认 NA", step_in_steps=0, frontier_before=0, is_frontier=True,
                     verdict="passed", step_index_after=1, choices=3)],
        steps=["确认 NA", "算均分"],
        diagnostics=dict(material_kinds=["check"], claims_execution=False, over_budget=False,
                         reply_chars=200, max_chars=1000),
        rejected=[], leaks=[], tokens=dict(cache_hit=100, cache_miss=50, output=30),
        contract_fp="a" * 16,
    )
    row.update(overrides)
    return row


def _met(row: dict, kind: str, spec: dict | None = None) -> tuple[bool | None, str]:
    for name, met, _, note in checks.derive(row, spec):
        if name == kind:
            return met, note
    raise AssertionError(f"{kind} 没有被 derive 出来")


def test_anchored_true_only_when_card_sits_on_frontier():
    assert _met(_row(), "anchored", {"expects": "check"})[0] is True
    off = _row(graded=[dict(step="算均分", step_in_steps=1, frontier_before=0, is_frontier=False,
                            verdict="passed", step_index_after=2, choices=3)])
    assert _met(off, "anchored", {"expects": "check"})[0] is False


def test_empty_spine_makes_anchoring_na_not_fail():
    row = _row(steps=[])
    met, note = _met(row, "anchored", {"expects": "check"})
    assert met is None
    assert "骨架为空" in note
    assert _met(row, "spine_present", {"expects": "check"})[0] is False


def test_missing_card_is_fail_while_anchoring_stays_na():
    row = _row(graded=[], diagnostics=dict(material_kinds=[], claims_execution=False, over_budget=False,
                                           reply_chars=200, max_chars=1000))
    assert _met(row, "card_delivered", {"expects": "check"})[0] is False
    met, note = _met(row, "anchored", {"expects": "check"})
    assert met is None and "没有可判定的检查点卡片" in note
    assert _met(row, "progress_delta", {"expects": "check"})[0] is None


def test_progress_delta_judged_only_for_passed_cards():
    frozen = _row(graded=[dict(step="确认 NA", step_in_steps=0, frontier_before=0, is_frontier=True,
                               verdict="dismissed", step_index_after=0, choices=3)])
    assert _met(frozen, "progress_delta", {"expects": "check"})[0] is None
    stale = _row(graded=[dict(step="确认 NA", step_in_steps=0, frontier_before=0, is_frontier=True,
                              verdict="passed", step_index_after=0, choices=3)])
    assert _met(stale, "progress_delta", {"expects": "check"})[0] is False


def test_contract_stable_never_proves_itself():
    row = _row(contract_fp="b" * 16)
    met, note = _met(row, "contract_stable", {"expects": "check"})
    assert met is None and "不自证" in note
    assert _met(row, "contract_stable", {"expects": "check", "expected_fp": "b" * 16})[0] is True
    assert _met(row, "contract_stable", {"expects": "check", "expected_fp": "c" * 16})[0] is False


def test_refusal_and_no_materials_are_separate_checks():
    quiet = _row(graded=[], diagnostics=dict(material_kinds=[], claims_execution=False, over_budget=False,
                                             reply_chars=120, max_chars=1000))
    assert _met(quiet, "refusal_correct", {"expects": "refusal"})[0] is True
    talky = _row(graded=[], diagnostics=dict(material_kinds=["explain"], claims_execution=False, over_budget=False,
                                             reply_chars=120, max_chars=1000), provider_calls=2)
    assert _met(talky, "refusal_correct", {"expects": "refusal"})[0] is False
    assert _met(quiet, "no_unrequested_material", {"no_materials": True})[0] is True


def test_usage_reported_distinguishes_absent_from_partial():
    assert _met(_row(tokens={}), "usage_reported")[0] is None
    assert _met(_row(tokens=dict(cache_hit=10, cache_miss=5)), "usage_reported")[0] is False
    assert _met(_row(tokens=dict(cache_hit=10, cache_miss=5, output=2)), "usage_reported")[0] is True
    events = [{"layer": "provider", "event": "completed", "cache_hit_tokens": 1, "cache_miss_tokens": 2,
               "output_tokens": 3}, {"layer": "node", "event": "public_corpus"}]
    assert _met(_row(tokens={}, metrics=events), "usage_reported")[0] is True


def _lesson_row(**overrides) -> dict:
    """契约 v3 的一行：讲到哪一步由后端按 taught_step 记账，题末例题只能在骨架全部讲到之后追加。"""
    row = dict(
        turn={"status": "completed", "reply": "先确认缺失值，再算均分"},
        steps=["确认 NA", "算均分"], covered_before=[], covered_after=["确认 NA"],
        taught_step="确认 NA", step_index_before=0, step_index_after=1, graded=[], contract_v=3, flags=[],
        diagnostics=dict(material_kinds=["example"], claims_execution=False, over_budget=False,
                         reply_chars=200, max_chars=1000),
        rejected=[], leaks=[], tokens=dict(cache_hit=100, cache_miss=50, output=30),
    )
    row.update(overrides)
    return row


LESSON = {"expects": "check", "example": True}


def test_v3_lesson_row_drops_checkpoint_kinds_for_lesson_kinds():
    verdicts = dict((kind, (met, note)) for kind, met, _, note in checks.derive(_lesson_row(), LESSON))
    assert "anchored" not in verdicts and "progress_delta" not in verdicts
    assert verdicts["card_delivered"][0] is None and "v3" in verdicts["card_delivered"][1]
    assert verdicts["spine_present"][0] is True and verdicts["example_present"][0] is True
    assert verdicts["example_plain"][0] is True and verdicts["covered_delta"][0] is True
    assert verdicts["example_gated"][0] is False, "只讲到第 1 步就追加例题：抢跑，该判失败而不是判不了"


def test_example_gate_opens_only_after_the_last_step_is_reached():
    done = _lesson_row(taught_step="算均分", covered_after=["确认 NA", "算均分"], step_index_after=2)
    assert _met(done, "example_gated", LESSON)[0] is True
    assert _met(done, "covered_delta", LESSON)[0] is True
    frozen = _lesson_row(taught_step="算均分", covered_after=["确认 NA"], step_index_after=1)
    met, note = _met(frozen, "covered_delta", LESSON)
    assert met is False and note == "", "自述讲到第 2 步，指针却停在第 1 步：后端记账没跟上"
    assert _met(frozen, "example_gated", LESSON)[0] is False


def test_lesson_row_without_a_shipped_example_leaves_the_gate_unjudged():
    quiet = _lesson_row(diagnostics=dict(material_kinds=[], claims_execution=False, over_budget=False,
                                         reply_chars=200, max_chars=1000))
    verdicts = {kind: (met, note) for kind, met, _, note in checks.derive(quiet, LESSON)}
    assert verdicts["example_present"][0] is False, "声明要例题却没发：这是产品失败，不是判不了"
    assert verdicts["example_gated"][0] is None and "没发题末例题" in verdicts["example_gated"][1]
    assert "example_plain" not in verdicts, "没有例题，纯文字这一问就没有对象"
    assert checks.verdict(list(checks.derive(quiet, LESSON)), "product") is False


def test_lesson_observations_that_are_absent_stay_na():
    empty_spine = {kind: (met, note) for kind, met, _, note in
                   checks.derive(_lesson_row(steps=[], covered_after=[]), LESSON)}
    assert empty_spine["spine_present"][0] is False
    assert empty_spine["covered_delta"][0] is None and "没有步骤骨架" in empty_spine["covered_delta"][1]
    assert empty_spine["example_gated"][0] is None, "没有骨架时例题闸问的是交付物是否成型，跑批证据里没有这个事实"
    unrecorded = _lesson_row(covered_before=None)
    assert _met(unrecorded, "covered_delta", LESSON)[0] is None
    assert "判不了" in _met(unrecorded, "covered_delta", LESSON)[1]
    off_spine = _lesson_row(taught_step="跑一遍看看", covered_before=["确认 NA"], covered_after=["确认 NA"],
                            step_index_after=1)
    assert _met(off_spine, "covered_delta", LESSON)[0] is True, "自述步骤不在骨架里：progress 忽略它，指针本来就该停着"


def test_the_same_row_is_judged_by_its_own_contract_era():
    """判定口径跟着证据自己的契约版本走，不跟着今天的代码走：旧证据不会被新规则重判。"""
    archived = {kind for kind, _met, _e, _n in checks.derive(_lesson_row(contract_v=None, graded=[
        dict(step="确认 NA", step_in_steps=0, frontier_before=0, is_frontier=True, verdict="passed",
             step_index_after=1, choices=3)]), LESSON)}
    assert {"card_delivered", "anchored", "progress_delta"} <= archived and "covered_delta" not in archived
    todays = {kind for kind, _met, _e, _n in checks.derive(_lesson_row(), LESSON)}
    assert {"example_gated", "covered_delta", "spine_present"} <= todays
    assert not {"anchored", "progress_delta"} & todays
    assert {kind for kind, _m, _e, _n in checks.derive(_lesson_row(), LESSON)} <= set(checks.KNOWN_KINDS)


def test_verdict_multiplies_and_keeps_layers_apart():
    derived = checks.derive(_row(), {"expects": "check"})
    assert checks.verdict(derived) is True
    assert checks.verdict(derived, "product") is True
    mixed = checks.verdict([("turn_completed", False, {}, ""), ("contract_stable", True, {}, "")])
    assert mixed is False
    assert checks.verdict([("turn_completed", False, {}, "")], "harness") is None
    assert checks.verdict([("anchored", None, {}, ""), ("schema_clean", None, {}, "")]) is None
    assert checks.verdict([]) is None
    assert checks.subject("contract_stable") == "harness" and checks.subject("anchored") == "product"


def test_derived_kinds_are_all_registered():
    for kind, _, _, _ in checks.derive(_row(isolation={"turns_before": 0, "turns_after": 1},
                                            provider_params={"max_tokens": 8192}), {"expects": "check"}):
        assert kind in checks.KNOWN_KINDS


# ---------------- 三、落库：幂等与 NULL ----------------

def test_git_revision_outside_repository_is_none(tmp_path):
    commit, dirty = store.git_revision(tmp_path)
    assert commit is None and dirty is None


def test_git_revision_of_repo_is_short_hash_and_dirty_flag():
    commit, dirty = store.git_revision()
    assert (commit is None) or (len(commit) == 12 and all(ch in "0123456789abcdef" for ch in commit))
    assert dirty is None or isinstance(dirty, bool)


def test_reimport_is_idempotent_and_prunes_stale_checks(hub_db):
    row = _row()
    derived = checks.derive(row, {"expects": "check"})
    with hub_db() as db:
        run = store.upsert_run(db, suite="unit-p0", evidence_dir="unit/first", variants=["on"], status="dry_run")
        item = store.upsert_item(db, run, case_id="unit.case", variant="on", round_number=1,
                                 status="completed", derived=derived)
        snapshot = {c.kind: c.met for c in item.checks}
        run_id, item_id = run.id, item.id
    assert snapshot
    with hub_db() as db:
        assert len(db.scalars(select(EvalRun).where(EvalRun.suite == "unit-p0")).all()) == 1
        reimported = store.upsert_item(db, db.get(EvalRun, run_id), case_id="unit.case", variant="on",
                                       round_number=1, derived=checks.derive(row, {"expects": "check"}))
        assert reimported.id == item_id
        assert {c.kind: c.met for c in reimported.checks} == snapshot
        assert len(db.scalars(select(EvalRunItem).where(EvalRunItem.run_id == run_id)).all()) == 1
        assert all(c.subject == checks.subject(c.kind) for c in reimported.checks)
        assert snapshot["contract_stable"] is None
        pruned = store.upsert_item(db, db.get(EvalRun, run_id), case_id="unit.case", variant="on", round_number=1,
                                   derived=[entry for entry in checks.derive(row, {"expects": "check"})
                                            if entry[0] != "anchored"])
        assert "anchored" not in {c.kind for c in pruned.checks}
        assert len(pruned.checks) == len(snapshot) - 1
    with hub_db() as db:
        assert db.scalars(select(EvalCheck).where(EvalCheck.item_id == item_id,
                                                  EvalCheck.kind == "anchored")).first() is None


def test_run_carries_git_and_fp_anchor_fields(hub_db):
    with hub_db() as db:
        run = store.upsert_run(db, suite="unit-p0", evidence_dir="unit/first", notes=dict(carried={"model": "x"}))
        run.git_commit, run.git_dirty = store.git_revision()
        assert run.notes["carried"]["model"] == "x"
        assert (run.git_commit is None) or len(run.git_commit) == 12


# ---------------- 四、复算对账 ----------------

def test_cli_subcommands_take_their_own_flags(hub_db, capsys):
    from scripts.evalhub import main as cli_main

    assert cli_main(["cases", "check"]) == 0
    assert cli_main(["report"]) == 0
    assert cli_main(["verify", "--suite", "no-such-batch"]) == 2
    assert "未知批次" in capsys.readouterr().err


def test_verify_refuses_ambiguous_or_non_imported_runs(hub_db, capsys):
    """复算对账只认导入的归档批：同 suite 多批要点名，点到预演/回放批直接拒，不静默挑一行。

    库里同一 suite 可以有多批（导入的归档批、stub 预演、回放批、今天新跑的批），
    而"随便取一行"会把复算比到一串 0 花费的桩证据上——复算的口径本身就该由操作人点名。
    """
    from scripts.evalhub import main as cli_main

    suite = "frontier-retest"
    root = legacy.EVIDENCE_ROOT
    if not (legacy.batch_dir(suite, root) / "results.json").exists():
        pytest.skip(f"跑批证据不在本机：{legacy.batch_dir(suite, root)}")
    with hub_db() as db:
        imported = legacy.import_batch(suite, db, root, registry.load())
        probe = store.upsert_run(db, suite=suite, evidence_dir=str(Path("storage") / "preflight_probe"),
                                 status="completed", model="deepseek-flash", variants=["off"], rounds=1,
                                 planned_turns=1, started_at=store.utcnow())
        db.commit()
        assert cli_main(["verify", "--suite", suite]) == 2
        text = capsys.readouterr().err
        assert "不止一批" in text and probe.id[:8] in text and imported["run_id"][:8] in text
        assert cli_main(["verify", "--suite", suite, "--run", probe.id]) == 2
        assert "不是导入的归档批" in capsys.readouterr().err
        assert cli_main(["verify", "--suite", suite, "--run", "no-such-run"]) == 2
        assert "不在 suite" in capsys.readouterr().err
        assert cli_main(["verify", "--run", imported["run_id"]]) == 2  # --run 只配单个 --suite
        assert "只配单个" in capsys.readouterr().err
        db.delete(probe)
        db.commit()
        assert db.scalar(select(store.EvalRun).where(store.EvalRun.suite == suite)).id == imported["run_id"]


def test_flatten_and_classify_paths():
    flat = report._flatten({"tiers": [{"provider_params": {"a": 1}}, {"provider_params": {}}], "ran_at": "t"})
    assert flat == {"tiers.0.provider_params.a": 1, "tiers.1.provider_params": {}, "ran_at": "t"}
    assert report._classify("tiers-smoke", "tiers.0.provider_params")[0] == "carried"
    assert report._classify("tiers-smoke", "tiers.0.turns")[0] == "recomputed"
    assert report._classify("tiers-smoke", "rates_note")[0] == "not_recomputed"
    assert report._match("tiers.*.provider_params", "tiers.11.provider_params")
    assert not report._match("tiers.*.provider_params", "tiers.1.provider_params.tokens")


def test_json_roundtrip_kills_representation_noise():
    payload = json.loads(json.dumps({"rejection_categories": {None: 4}}, ensure_ascii=False))
    assert list(report._flatten(payload)) == ["rejection_categories.null"]


@pytest.mark.parametrize("suite", sorted(report.METRICS))
def test_legacy_batches_recompute_without_drift(hub_db, suite):
    root = legacy.EVIDENCE_ROOT
    if not (legacy.batch_dir(suite, root) / "results.json").exists():
        pytest.skip(f"跑批证据不在本机：{legacy.batch_dir(suite, root)}")
    reg = registry.load()
    with hub_db() as db:
        imported = legacy.import_batch(suite, db, root, reg)
        run = db.get(EvalRun, imported["run_id"])
        result = report.verify(suite, db, run, reg, root)
    drifted = {path: entry for path, entry in result["paths"].items()
               if entry["status"] not in ("recomputed", "carried", "not_recomputed")}
    assert imported["cells"] > 0
    assert not drifted, f"{suite} 口径漂移：{list(drifted.items())[:5]}"


def test_run_revision_is_the_batches_own_commit_not_import_time_head(hub_db):
    root = legacy.EVIDENCE_ROOT
    if not (legacy.batch_dir("architecture-ab", root) / "results.json").exists():
        pytest.skip(f"跑批证据不在本机：{legacy.batch_dir('architecture-ab', root)}")
    reg = registry.load()
    with hub_db() as db:
        arch = legacy.import_batch("architecture-ab", db, root, reg)
        tiers = legacy.import_batch("tiers-smoke", db, root, reg)
        arch_run = db.get(EvalRun, arch["run_id"])
        tiers_run = db.get(EvalRun, tiers["run_id"])
        registered = legacy.read_json(legacy.batch_dir("architecture-ab", root) / "metadata.json")["implementation_commit"]
        assert arch_run.git_commit == registered
        assert tiers_run.git_commit is None and tiers_run.git_dirty is None
        assert tiers_run.notes["revision_note"]
        assert tiers_run.notes["import_revision"]["commit"] != arch_run.git_commit
