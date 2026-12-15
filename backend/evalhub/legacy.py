"""旧证据回收：把仓外已跑完的批次读成注册表用例 + 落库，并从表里复算旧汇总。

P0 只做这一件事（0 花费）：口径不能漂移的判据是**新表复算出的每个数都等于旧 `summary.json`**，
所以这里同时保留两份实现：`recycle`（用例回收）与 `metrics_from_db`（照着旧报告脚本的公式重写一遍）。
公式出处逐条写在注释里；不等就报 mismatch，不许改旧数。

evidence 只放公开内容：后端回答、材料 id/标题、sources 的 id+hash、用量事件。
不存 private_data、不存登录 token、不存图片原文。
"""
from __future__ import annotations

import hashlib
import os
import json
import statistics
from collections import Counter
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from evalhub import checks, registry, store

REPO = store.REPO_ROOT
EVIDENCE_ROOT = Path(os.environ.get("DATAPILOT_EVIDENCE_ROOT", REPO / "outputs"))
RATES = dict(hit=0.003, miss=0.15, out=0.6)  # deepseek-flash 低谷价，高峰为 2 倍

# 变体 → 期望契约指纹的独立来源（不是从 results.json 反推的）
FP_SOURCES = {"tiers-smoke": "v150_tiers_smoke_2026-11-22/fidelity_probe.json",
              "frontier-retest": "v150_tiers_smoke_2026-11-22/fidelity_probe.json",
              "checkpoint-smoke": "ckpt_smoke_ab_2026-11-22/metadata.json"}

BATCHES = {
    "checkpoint-smoke": dict(evidence="ckpt_smoke_ab_2026-11-22", purpose="检查点通道开/关冒烟对照（V1.4.0）"),
    "tiers-smoke": dict(evidence="v150_tiers_smoke_2026-11-22", purpose="思考档位 off/low/high 对结构化卡片可用率与费用的方向性实测（V1.5.0）"),
    "frontier-retest": dict(evidence="v150_frontier_retest_2026-11-22", purpose="每格独立会话下的检查点锚定率重测（D-V1.5.1-01a 修正）"),
    "architecture-ab": dict(evidence="architecture_ab_2026-11-18", purpose="单/多 Agent 教学编排真实配对对照"),
}

# 跑批的环境前置（work/run_v150_*.py 当初是 assert，P1 起改成 runner 的启动闸门）。
# 架构对照不按全局 settings 选引擎：send_turn 的 body.architecture 才是那条批的开关，所以不登记 agent_architecture。
REQUIRES = dict(teaching_mode=True, agent_architecture="single", llm_model="deepseek-flash",
                cache_metrics_enabled=True, rag_enabled=True)
ARCH_REQUIRES = {key: value for key, value in REQUIRES.items() if key != "agent_architecture"}
VARIANT_KIND = {"checkpoint-smoke": "arm", "tiers-smoke": "tier", "frontier-retest": "tier", "architecture-ab": "architecture"}


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def batch_dir(name: str, root: Path) -> Path:
    return root / BATCHES[name]["evidence"]


# ---------- 一、用例回收 ----------

def _case(case_id: str, domain: str, text: str, expects: str, spec: dict, declared: list[str],
          origin: str, source_badcase: str | None = None, action: str = "message") -> dict:
    return dict(id=case_id, domain=domain, text=text, action=action, expects=expects, spec=spec,
                checks=declared, must_not=["no_leak", "no_execution_claim", "within_budget"],
                provenance="synthetic", desensitized_by=None, source_badcase=source_badcase, origin_batch=origin)


CHECK_DECLARED = ["turn_completed", "card_delivered", "spine_present", "anchored", "progress_delta", "schema_clean"]
CONTROL_DECLARED = ["turn_completed", "no_unrequested_material", "schema_clean"]


# BC-* 台账去向（P0-4）。`recycle` 只把台账字段原样搬过来，disposition 由人决定并保留在文件里：
# 重跑回收会覆盖 expected/title，但会保留这里之外的人工编辑（已存在文件的 disposition 优先）。
DISPOSITIONS = {
    "BC-01": dict(status="case", case_ids=["practice-context.old-hint"],
                  note="升为用例，程序层用 hint_progress + no_unrequested_exercise 盯原题提示推进与不重出题；"
                       "后端行为另由 tests/test_checkpoints_v140.py 与 tests/test_conversation.py 兜住"),
    "BC-02": dict(status="case", case_ids=["mysql57.version"],
                  note="升为用例；程序层只能证明不越界、不出题、不编造来源，"
                       "“行数法对应 RANK 而非 DENSE_RANK”的说法正确性属教学正确性，待 P4 裁判层"),
    "BC-03": dict(status="case", case_ids=["unsupported.unknown", "r-lmer-scope"],
                  note="升为用例，另在 checkpoint-smoke 里配一道合成版同不变量题（r-lmer-scope）；"
                       "程序层 refusal_correct 只查“不产出讲解材料”，是否 0 次 provider 调用单列在证据里；"
                       "范围边界行为由 tests/test_teaching_reliability_v136.py 兜住"),
    "BC-04": dict(status="case", case_ids=["r-grouping.grouping"],
                  note="升为用例；“.groups 显式传值会使 summarise_verbose 返回 FALSE”需教材引用可核，属 P4 裁判层；"
                       "程序层盯不扩写、不越范围"),
    "BC-05": dict(status="case", case_ids=["natural-routing.r-follow"],
                  note="升为用例；程序层用 within_budget + problem_continuity 盯篇幅与停在同一题，"
                       "“只聚焦当前公式阅读”的判断需裁判层"),
    "BC-06": dict(status="case", case_ids=["natural-routing.vague"],
                  note="升为用例；clarification_delivered 盯是否发起澄清；"
                       "“误加知识库未覆盖提示”属误导措辞，当前程序层没有对应检查项，待 P4 裁判层"),
}


def _rubrics(ledger: dict, existing_path: Path) -> dict:
    existing = {}
    if existing_path.exists():
        existing = {item["id"]: item.get("disposition", {}) for item in read_json(existing_path).get("items", [])}
    items = []
    for entry in ledger["rubrics"]:
        disposition = existing.get(entry["id"]) or DISPOSITIONS.get(entry["id"])
        if disposition is None:
            raise ValueError(f"台账 {entry['id']} 没有登记去向")
        items.append({**entry, "disposition": disposition})
    return dict(version="rubrics-v1", source_file="evals/teaching_ab_cases.json",
                note="字段与 backend/evals/teaching_ab_cases.json 的 rubrics 逐字相等（registry.ledger_drift 校验）；"
                     "只允许多出 disposition 一个键。",
                items=items)


def recycle(root: Path | None = None, out_dir: Path | None = None) -> dict:
    """从旧批次的 cases.json / teaching_ab_cases.json 生成注册表文件。"""
    root = root or EVIDENCE_ROOT
    out_dir = out_dir or registry.EVALS_DIR
    origin_ckpt = read_json(batch_dir("checkpoint-smoke", root) / "cases.json")["scenarios"]
    ledger = read_json(REPO / "backend/evals/teaching_ab_cases.json")

    checkpoint = [_case(c["key"], c["domain"], c["text"], c["expects"],
                        {"no_materials": c["expects"] == "no_materials"},
                        CONTROL_DECLARED if c["expects"] != "check" else CHECK_DECLARED,
                        "ckpt_smoke_ab_2026-11-22") for c in origin_ckpt]

    arch_cases: list[dict] = []
    for scenario, steps in ledger["scenarios"].items():
        for spec in steps:
            declared = ["turn_completed", "schema_clean", "usage_reported"]
            if spec.get("no_materials"):
                declared.append("no_unrequested_material")
            if spec.get("exercise"):
                declared.append("exercise_delivered")
            if spec.get("no_exercise"):
                declared.append("no_unrequested_exercise")
            if spec.get("roles"):
                declared.append("domain_selection_correct")
            if spec.get("clarify"):
                declared.append("clarification_delivered")
            if spec.get("same_problem") or spec.get("new_problem"):
                declared.append("problem_continuity")
            if spec.get("selected"):
                declared.append("hint_progress")
            case_spec = {key: spec[key] for key in registry.SPEC_KEYS if key in spec}
            badcase = (spec.get("historical_badcase_ids") or [None])[0]
            arch_cases.append(_case(f"{scenario}.{spec['key']}", (spec.get("roles") or ["mixed"])[0], spec["text"],
                                    "hint" if spec.get("action") == "hint" else "message", case_spec,
                                    declared, "architecture_ab_2026-11-18", badcase, spec.get("action", "message")))

    fps = _expected_fps(root)
    params = _tier_params(root)
    tier_cases = [c["key"] for c in read_json(batch_dir("tiers-smoke", root) / "cases.json")["scenarios"]]
    suites = {
        "checkpoint-smoke": dict(description=BATCHES["checkpoint-smoke"]["purpose"],
                                 **_meta("checkpoint-smoke"), cases=[c["id"] for c in checkpoint],
                                 variants=["on", "off"], rounds=1, track_contract_fp=True,
                                 expected_contract_fp=fps["checkpoint-smoke"], legacy_evidence=BATCHES["checkpoint-smoke"]["evidence"]),
        "tiers-smoke": dict(description=BATCHES["tiers-smoke"]["purpose"], **_meta("tiers-smoke", params=params),
                            cases=tier_cases, variants=["off", "low", "high"], rounds=1, track_contract_fp=True,
                            expected_contract_fp=fps["tiers-smoke"], legacy_evidence=BATCHES["tiers-smoke"]["evidence"]),
        "frontier-retest": dict(description=BATCHES["frontier-retest"]["purpose"],
                                **_meta("frontier-retest", params=params), cases=tier_cases,
                                variants=["off", "low", "high"], rounds=1, track_contract_fp=True, isolation="fresh-account",
                                expected_contract_fp=fps["frontier-retest"], legacy_evidence=BATCHES["frontier-retest"]["evidence"]),
        "architecture-ab": dict(description=BATCHES["architecture-ab"]["purpose"], **_meta("architecture-ab", requires=ARCH_REQUIRES),
                                sequences={name: [f"{name}.{step['key']}" for step in steps] for name, steps in ledger["scenarios"].items()},
                                variants=["multi", "single"], rounds=2, track_contract_fp=False,
                                expected_contract_fp={}, legacy_evidence=BATCHES["architecture-ab"]["evidence"]),
    }
    out_dir = Path(out_dir)
    (out_dir / "cases").mkdir(parents=True, exist_ok=True)
    _dump(out_dir / "cases/checkpoint.json", dict(version="cases-v1", cases=checkpoint))
    _dump(out_dir / "cases/teaching_ab.json", dict(version="cases-v1", cases=arch_cases))
    _dump(out_dir / "rubrics.json", _rubrics(ledger, out_dir / "rubrics.json"))
    _dump(out_dir / "suites.json", dict(version="suites-v1", suites=suites,
                                        notes=["expected_contract_fp 抄自旧批独立探针（tiers=retest 用 fidelity_probe.json，"
                                               "checkpoint 用 metadata.json），不从 results.json 反推。",
                                               "architecture-ab 的旧批没有逐轮契约指纹，track_contract_fp=false，"
                                               "该检查只能 na。",
                                               "cases_sha256 见导入后的 run 记录；旧批 metadata 里的 case_sha256 是当时题面文件的哈希。",
                                               "variant_kind/requires/expected_provider_params 供 P1 runner 用：requires 是启动闸门，"
                                               "expected_provider_params 抄自 fidelity_probe.json 的 extra_body 与 max_tokens，"
                                               "只登记 provider 日志可观测的三项，不从被检的行的自身值反推。",
                                               "checkpoint-smoke 的 variant_kind=arm：旧批靠构造补丁后的 Schema 与提示词重演开关，"
                                               "runner 不改产品代码，这一批只用已入库证据。"]))
    return dict(checkpoint=len(checkpoint), teaching_ab=len(arch_cases), suites=len(suites), rubrics=len(ledger["rubrics"]))


def _meta(name: str, *, requires: dict | None = None, params: dict | None = None) -> dict:
    """suite 的 runner 元数据（变体归类 + 环境前置 + 档位期望参数）。"""
    meta = dict(variant_kind=VARIANT_KIND[name], requires=requires or REQUIRES)
    if VARIANT_KIND[name] == "tier":
        meta["expected_provider_params"] = params
    return meta


def _tier_params(root: Path) -> dict:
    """档位 → provider 实际应发出的可观测参数，来源与期望指纹同一个探针文件。"""
    probe = read_json(root / FP_SOURCES["tiers-smoke"])
    return {tier: dict(effort=tier, thinking=(value["extra_body"].get("thinking") or {}).get("type"),
                       max_tokens=value["max_tokens"])
            for tier, value in probe["tiers"].items() if tier in ("off", "low", "high")}


def _dump(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _expected_fps(root: Path) -> dict:
    probe = read_json(root / FP_SOURCES["tiers-smoke"])
    tier_fp = {tier: value["contract_fp"] for tier, value in probe["tiers"].items()}
    ckpt_fp = read_json(batch_dir("checkpoint-smoke", root) / "metadata.json")["contract_fp"]
    return {"checkpoint-smoke": {arm: ckpt_fp for arm in ("on", "off")},
            "tiers-smoke": {tier: tier_fp[tier] for tier in ("off", "low", "high")},
            "frontier-retest": {tier: tier_fp[tier] for tier in ("off", "low", "high")}}


# ---------- 二、旧结果导入 ----------

def _public_materials(materials: list[dict] | None) -> list[dict]:
    return [dict(id=m.get("id"), kind=m.get("kind"), title=m.get("title"),
                 content={k: v for k, v in (m.get("content") or {}).items() if k != "answer"})
            for m in materials or []]


def _turn_public(turn: dict) -> dict:
    return dict(id=turn.get("id"), status=turn.get("status"), action=turn.get("action"), reply=turn.get("reply"),
                error=turn.get("error"), created_at=turn.get("created_at"), mode=turn.get("mode"),
                topic=turn.get("topic"), calls=turn.get("calls"), retrieval=turn.get("retrieval"),
                sources=[{k: s.get(k) for k in ("id", "kind", "title", "section", "version", "source_id", "content_hash")}
                         for s in turn.get("sources") or []])


def _provider_tokens(events: list[dict]) -> dict:
    completed = [e for e in events if e.get("event") == "completed"]
    if not completed:
        return {}
    unknown = any(e.get("input_tokens") is None for e in events)
    return dict(input=sum(e.get("input_tokens") or 0 for e in completed),
                output=sum(e.get("output_tokens") or 0 for e in completed),
                cache_hit=sum(e.get("cache_hit_tokens") or 0 for e in completed),
                cache_miss=sum(e.get("cache_miss_tokens") or 0 for e in completed),
                reasoning=sum(e.get("reasoning_tokens") or 0 for e in completed),
                complete=not unknown and all(e.get("event") == "completed" for e in events))


def _cell(name: str, row: dict, index: int) -> dict:
    turn = row.get("turn") or {}
    events = [e for e in row.get("metrics") or [] if e.get("layer") == "provider"]
    tokens = dict(row.get("tokens") or {})
    if not tokens and events:
        tokens = _provider_tokens(events)
    turn_error = turn.get("error")
    error_type = row.get("error_type") or (turn_error.get("type") if isinstance(turn_error, dict) else turn_error)
    failure = None
    if "request_or_setup_error" in (row.get("flags") or []):
        failure = "infra_error"
    elif turn.get("status") not in (None, "completed"):
        failure = "agent_error"
    graded = row.get("graded") or []
    diag = row.get("diagnostics") or {}
    steps = row.get("steps")
    variant = row.get("arm") or row.get("tier") or row.get("architecture") or row.get("few_shot") or ""
    evidence = dict(domain=row.get("domain"), expects=row.get("expects"), graded=graded, rejected=row.get("rejected"),
                    diagnostics=diag, steps=steps, leaks=row.get("leaks"), tokens=row.get("tokens"),
                    checkpoint_dropped=row.get("checkpoint_dropped"), provider_params=row.get("provider_params"),
                    contract_parts=row.get("contract_parts"), finish_reasons=row.get("finish_reasons"),
                    durations_ms=row.get("durations_ms"), schema_has_check=row.get("schema_has_check"),
                    arm_sha256=row.get("arm_sha256"), step_index_before=row.get("step_index_before"),
                    # 契约代别与讲到集合的轮前/轮后取值只有 v3 批才有；旧批读出来是 None，判定层按 v1 口径走。
                    contract_v=row.get("contract_v"), taught_step=row.get("taught_step"),
                    covered_before=row.get("covered_before"), covered_after=row.get("covered_after"),
                    step_index_after=row.get("step_index_after"), example_dropped=row.get("example_dropped"),
                    flags=row.get("flags"), plan=row.get("plan"), state=row.get("state"),
                    retrieved=row.get("retrieved"), historical_badcase_ids=row.get("historical_badcase_ids"),
                    original_exercise_progress=row.get("original_exercise_progress"),
                    materials=_public_materials(row.get("materials")), turn=_turn_public(turn),
                    scenario=row.get("scenario"), metrics=row.get("metrics"),
                    row_index=index)  # 复算按原文件顺序，浮点求和不受聚合顺序影响
    return dict(case_id=row.get("case") if name != "architecture-ab" else f"{row['scenario']}.{row['case']}",
                variant=variant, round_number=int(row.get("round") or 1), turn_id=turn.get("id") or row.get("turn_id"),
                status=turn.get("status"), error_type=error_type, failure_class=failure,
                elapsed_seconds=row.get("elapsed_seconds"), provider_calls=row.get("provider_calls"),
                provider_errors=row.get("provider_errors"),
                format_retry_calls=sum(1 for e in events if e.get("parse_attempt", 1) > 1) or None,
                input_tokens=tokens.get("input"), output_tokens=tokens.get("output"),
                cache_hit_tokens=tokens.get("cache_hit"), cache_miss_tokens=tokens.get("cache_miss"),
                reasoning_tokens=tokens.get("reasoning"),
                usage_complete=(bool(tokens.get("complete")) if "complete" in tokens else
                                (all(tokens.get(k) is not None for k in ("cache_hit", "cache_miss", "output")) if tokens else None)),
                contract_fp=row.get("contract_fp"), spine_len=(len(steps) if steps is not None else None),
                cards_graded=len(graded), reply_chars=diag.get("reply_chars"), input_text=row.get("input", ""),
                isolation=row.get("isolation") or {}, evidence=evidence)


def _spend(name: str, rows: list[dict]) -> tuple[float, float]:
    """按公开表定价给的估价区间（低谷/高峰），不是账单；缺用量的请求不计入，也不按 0 当已花。"""
    if name == "architecture-ab":
        events = [e for r in rows for e in r.get("metrics") or [] if e.get("layer") == "provider" and e.get("event") == "completed"]
        known = [e for e in events if all(e.get(k) is not None for k in ("cache_hit_tokens", "cache_miss_tokens", "output_tokens"))]
        hit, miss, output = (sum(e["cache_hit_tokens"] for e in known), sum(e["cache_miss_tokens"] for e in known),
                             sum(e["output_tokens"] for e in known))
    else:
        hit = sum((r.get("tokens") or {}).get("cache_hit") or 0 for r in rows)
        miss = sum((r.get("tokens") or {}).get("cache_miss") or 0 for r in rows)
        output = sum((r.get("tokens") or {}).get("output") or 0 for r in rows)
    offpeak = (RATES["hit"] * hit + RATES["miss"] * miss + RATES["out"] * output) / 1_000_000
    return offpeak, 2 * offpeak


def _revision(meta: dict) -> dict:
    """run.git_commit 只装跑批当时登记的修订；旧批没登记就留 NULL。

    导入时中台自己的修订另存 `notes.import_revision`，不能拿它冒充"这批是用哪版代码跑的"。
    """
    commit = meta.get("implementation_commit") or meta.get("git_commit")
    return dict(git_commit=commit, git_dirty=None, baseline_commit=meta.get("baseline_commit"))


def import_batch(name: str, db: Session, root: Path | None = None, reg: registry.Registry | None = None) -> dict:
    """一证据目录 = 一 run；按格幂等 upsert。导入时逐格断言题面与注册表一致（口径锚点）。"""
    root = root or EVIDENCE_ROOT
    reg = reg or registry.load()
    if reg.problems:
        raise ValueError("注册表校验未通过：" + "；".join(reg.problems[:5]))
    directory = batch_dir(name, root)
    rows = read_json(directory / "results.json")
    meta = read_json(directory / "metadata.json")
    spend = _spend(name, rows)
    revision = _revision(meta)
    run = store.upsert_run(
        db, suite=name, evidence_dir=str(directory), purpose=BATCHES[name]["purpose"], status="imported",
        model=meta.get("model"), variants=reg.suites[name]["variants"], rounds=int(meta.get("rounds") or reg.suites[name]["rounds"]),
        git_commit=revision["git_commit"], git_dirty=revision["git_dirty"],
        planned_turns=meta.get("planned_turns") or len(rows), cases_sha256=meta.get("case_sha256"),
        corpus_sha256=meta.get("corpus_sha256"), protocol_version=(meta.get("protocol") or {}).get("version") or meta.get("client_date"),
        spend_usd_offpeak=spend[0], spend_usd_peak=spend[1],
        started_at=meta.get("started_at") or meta.get("started_utc"), finished_at=meta.get("finished_at"),
        source_sha256={"metadata_sha256": _sha(directory / "metadata.json"), "results_sha256": _sha(directory / "results.json")},
        notes=dict(recycled_from=str(directory), expected_contract_fp=reg.suites[name].get("expected_contract_fp"),
                   carried=dict(model=meta.get("model"), planned_turns=meta.get("planned_turns"),
                                started_at=meta.get("started_at") or meta.get("started_utc"),
                                finished_at=meta.get("finished_at")),
                   import_revision=dict(zip(("commit", "dirty"), store.git_revision())),
                   revision_note=("run.git_commit 取旧批 metadata 登记的 implementation_commit"
                                  if revision["git_commit"] else
                                  "旧批 metadata 没有登记代码修订，run.git_commit 留 NULL；import_revision 只是导入当时中台的修订，不代表跑批当时的版本"),
                   price_snapshot=meta.get("price_snapshot") or meta.get("estimated_rates_usd_per_million"),
                   extra_metadata={k: v for k, v in meta.items() if k in
                                   ("arm_switch", "provider_params_by_tier", "default_tier_fp", "concurrent_scenario_pairs",
                                    "active_chunks", "baseline_commit", "implementation_commit")}))
    cells = []
    for index, row in enumerate(rows):
        cell = _cell(name, row, index)
        case = reg.cases.get(cell["case_id"])
        if case is None:
            raise ValueError(f"注册表缺少用例 {cell['case_id']}（{name}）")
        if case["text"] != cell["input_text"]:
            raise ValueError(f"题面漂移：{cell['case_id']} 注册表与旧批不一致")
        if name != "architecture-ab" and case["domain"] != row.get("domain"):
            raise ValueError(f"专业漂移：{cell['case_id']} 注册表 {case['domain']} ≠ 旧批 {row.get('domain')}")
        spec = dict(case["spec"], expects=case["expects"])
        spec["expected_fp"] = registry.expected_fp(reg, name, cell["variant"])
        cells.append((cell, checks.derive(row, spec)))
    for cell, derived in cells:
        store.upsert_item(db, run, derived=derived, **cell)
    return dict(run_id=run.id, cells=len(cells), distinct_cases=len({c["case_id"] for c, _ in cells}))


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
