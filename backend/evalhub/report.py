"""复算与对账：指标只从 evalhub 表读，公式照抄旧报告脚本，然后逐路径与旧汇总比。

为什么值得再做一遍：旧汇总的数只活在一次性脚本里，口径改了没人发现（锚定率那次就是）。
落表之后，同一套数必须能从新表复算出来；复算不等于旧数即视为口径漂移。

四种状态必须区分清楚，不许悄悄抹掉：
- `recomputed`：从 items/checks 复算得到，且与旧数相等。
- `carried`：旧批 metadata/协议里的登记值，只验"导入有没有原样带过来"。
- `not_recomputed`：报告脚本里的文本常量与人工复核结论，逐条声明理由后跳过。
- `mismatch` / `missing_in_recompute` / `extra_in_recompute`：口径漂移，必须解释后才能提交。
"""
from __future__ import annotations

import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from evalhub import checks, legacy, models, registry

RATES = dict(hit=0.003, miss=0.15, out=0.6)


def cells(db: Session, run_id: str) -> list[dict]:
    """一格 = 一次回答；按旧批 results.json 的原顺序返回，浮点求和顺序与旧数一致。"""
    out = []
    for item in db.scalars(select(models.EvalRunItem).where(models.EvalRunItem.run_id == run_id)).all():
        evidence = dict(item.evidence or {})
        out.append(dict(case_id=item.case_id, variant=item.variant, round_number=item.round_number,
                        status=item.status, elapsed=item.elapsed_seconds, calls=item.provider_calls,
                        errors=item.provider_errors, contract_fp=item.contract_fp, isolation=item.isolation or {},
                        failure_class=item.failure_class, error_type=item.error_type,
                        tokens=evidence.get("tokens") or {}, evidence=evidence,
                        checks={c.kind: c.met for c in item.checks}))
    return sorted(out, key=lambda cell: cell["evidence"].get("row_index", 0))


def usable(cells: list[dict], *, run_status: str | None = None) -> list[dict]:
    """指标分母只留真跑完的格：infra_error（跑批自己的错）与没跑完的格出去，agent_error 留着算失败。

    取消/失败的批整批不进指标——半截批的率不能和完整批并排比；但证据必须留在表里可查。
    """
    if run_status in ("cancelled", "failed", "running", "planned"):
        return []
    return [cell for cell in cells if cell.get("failure_class") != "infra_error" and cell.get("status") == "completed"]


def measured(cells: list[dict], *, run_status: str | None = None) -> list[dict]:
    """产品分母：整轮失败的格**留在**分母里。

    `usable` 回答"管线跑完了几格"（harness 口径），这里回答"产品在这些格上表现如何"：
    一轮硬失败就是没交付，把它从分母抹掉等于让产品自己给自己打分时只数成功的题。
    只有跑批侧的 infra_error 与压根没跑的格出去。旧两份手写报告用的就是这个口径
    （off 档卡片送达 3/6 而不是 3/5），P2 的复算按它对齐。
    """
    if run_status in ("cancelled", "failed", "running", "planned"):
        return []
    return [cell for cell in cells
            if cell.get("failure_class") != "infra_error" and cell.get("status") is not None]


# ---------------- P2：逐批通用报告 ----------------

Z_95 = 1.959963984540054
# 手写报告里"拒绝事件"不含 checkpoint_dropped，因为同一张卡已经在"检查点被丢弃"列单独计数；
# 沿用这条口径，但完整计数仍在 rejection_events 里原样给出，不藏任何一格。
# v3（V1.6.0）把被丢弃的可选附件换成题末例题，同一口径对两种事件名都成立：相加即完整事件数。
DROP_EVENTS = checks.DROP_EVENTS


class ReportRefused(Exception):
    """报告不成立：批次缺失、跨 suite 比、或整批不进指标。"""


def wilson(passed: int, judged: int, z: float = Z_95) -> list[float] | None:
    """二值通过率的 Wilson score 95% 区间。没有分母就给 None，不拿 [0,1] 冒充无知。"""
    if not judged:
        return None
    p = passed / judged
    denominator = 1 + z * z / judged
    center = (p + z * z / (2 * judged)) / denominator
    half = z * ((p * (1 - p) / judged + z * z / (4 * judged * judged)) ** 0.5) / denominator
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def check_rates(rows: list[dict]) -> dict:
    """逐检查项的三态计数：na 单独一列，既不算过也不从分母抹掉；区间只按已判定的格算。"""
    out = {}
    for kind in sorted({kind for cell in rows for kind in cell["checks"]}):
        values = [cell["checks"].get(kind) for cell in rows]
        judged = [value for value in values if value is not None]
        passed = sum(1 for value in judged if value)
        out[kind] = dict(subject=checks.subject(kind), cells=len(rows), passed=passed,
                         failed=len(judged) - passed, na=len(values) - len(judged),
                         ratio=round(passed / len(judged), 4) if judged else None,
                         wilson_95=wilson(passed, len(judged)))
    return out


def _rejection_names(rows: list[dict]) -> Counter:
    """两种旧批各用一种键（retest/tiers 用 event，checkpoint 用 category），前缀标出来不混为一谈。"""
    return Counter(str(entry.get("event") or f"category:{entry.get('category')}")
                   for cell in rows for entry in cell["evidence"].get("rejected") or [])


def variant_stats(variant: str, rows: list[dict]) -> dict:
    """一个变体一格的汇总：开销按全部已跑格算（失败轮也烧钱），质量率按检查项三态算。"""
    cards = [graded for cell in rows for graded in cell["evidence"].get("graded") or []]
    spine_cards = [graded for cell in rows for graded in cell["evidence"].get("graded") or []
                   if cell["evidence"].get("steps")]
    passed = [graded for graded in cards if graded.get("verdict") == "passed"]
    shipped = sum(1 for cell in rows if "check" in ((cell["evidence"].get("diagnostics") or {}).get("material_kinds") or []))
    examples = sum(1 for cell in rows if "example" in ((cell["evidence"].get("diagnostics") or {}).get("material_kinds") or []))
    empty_spine = [cell for cell in rows if not cell["evidence"].get("steps")]
    rejections = _rejection_names(rows)
    priced = [cell for cell in rows if all((cell["tokens"] or {}).get(key) is not None
                                           for key in ("cache_hit", "cache_miss", "output"))]
    cost = _cost(priced, ratio_round=4, usd_round=5, with_reasoning=True) if priced else {}
    replies = [(cell["evidence"].get("diagnostics") or {}).get("reply_chars") or 0 for cell in rows]
    out = dict(variant=variant, cells=len(rows),
               completed=sum(1 for cell in rows if cell["status"] == "completed"),
               hard_failed=sum(1 for cell in rows if cell["status"] != "completed"),
               provider_round_trips=sum(cell["calls"] or 0 for cell in rows),
               correction_rounds=sum(max((cell["calls"] or 1) - 1, 0) for cell in rows),
               provider_errors=sum(cell["errors"] or 0 for cell in rows),
               rejection_events=dict(rejections),
               rejection_events_total=sum(rejections.values()),
               rejections_excluding_drop=sum(value for name, value in rejections.items() if name not in DROP_EVENTS),
               checkpoint_dropped=rejections.get("checkpoint_dropped", 0),
               example_dropped=rejections.get("example_dropped", 0),
               cards_graded=len(cards), cards_judgeable=len(spine_cards),
               cards_anchored=sum(1 for graded in spine_cards if graded.get("is_frontier")),
               cards_unlocatable=sum(1 for graded in spine_cards if graded.get("step_in_steps") is None),
               cards_passed=len(passed),
               cards_passed_advanced=sum(1 for graded in passed if graded.get("step_index_after")
                                         == (graded.get("frontier_before") or 0) + 1),
               cards_passed_but_frozen=sum(1 for graded in passed if graded.get("step_index_after")
                                           == graded.get("frontier_before")),
               card_shipped=shipped,
               card_ratio=round(shipped / len(rows), 4) if rows else None,
               example_shipped=examples,
               example_ratio=round(examples / len(rows), 4) if rows else None,
               contract_v=sorted({value for cell in rows if (value := cell["evidence"].get("contract_v"))}),
               empty_spine_cells=len(empty_spine),
               empty_spine_with_card=sum(1 for cell in empty_spine if cell["evidence"].get("graded")),
               elapsed_mean_seconds=round(sum(cell["elapsed"] or 0 for cell in rows) / len(rows), 2) if rows else None,
               elapsed_max_seconds=max((cell["elapsed"] or 0) for cell in rows) if rows else None,
               reply_chars_mean=round(sum(replies) / len(replies)) if replies else None,
               contract_fp=sorted({cell["contract_fp"] for cell in rows if cell["contract_fp"]}),
               priced_cells=len(priced), unpriced_cells=len(rows) - len(priced),
               checks=check_rates(rows))
    out.update(cost)
    return out


def _boundaries(run, rows: list[dict], kept: list[dict]) -> list[str]:
    """固定的"结论边界"段：报告自动生成也甩不掉的口径声明。"""
    notes = (run.notes or {})
    rounds = max([cell["round_number"] for cell in rows] or [run.rounds or 1])
    cases = len({cell["case_id"] for cell in rows})
    out = [f"每格 {rounds} 轮、共 {cases} 题 {len(kept)} 格：样本只支持方向性判断，不支持显著性结论，"
           f"也不能外推到真实学生题目分布。Wilson 区间宽即证据弱，不要只读点估计。",
           "判定全部程序化（模型不参与打分）。`na` 既不算过也不从分母里抹掉，逐检查项单列。",
           "product 层是学生可见的产品不变量（可当门禁），harness 层是跑批自证（只用于报告可信度），"
           "两层各算各的通过率，永不合并成一个平均分。",
           "裁判层（P4）在人工一致性 ≥85% 且 κ ≥0.6 之前不出现在本报告里；本报告没有任何模型评分。"]
    if any(cell["checks"].get("tier_params_faithful") is None for cell in kept):
        out.append("`tier_params_faithful`/`contract_stable` 记 na 的格：该批未登记期望值，或跑批在 stub 下预演——"
                   "na 不是失败，也不能反过来当通过。")
    if run.status in ("cancelled", "failed"):
        out.append(f"本批状态 {run.status}：半截批不进指标，以下只是证据诊断（停止原因：{notes.get('stop_reason')}）。")
    if notes.get("preflight"):
        out.append("本批是 stub 预演（0 次 provider 往返、0 花费），只证明跑批管线，不作为任何教学质量证据。")
    if not run.git_commit:
        reason = notes.get("revision_note") or notes.get("import_revision") or "原因未登记"
        out.append(f"批次未登记产品修订（{reason}），不能据此断言这批是用哪版代码跑的。")
    spend = [run.spend_usd_offpeak, run.spend_usd_peak]
    unpriced = [cell for cell in kept if not all((cell["tokens"] or {}).get(key) is not None
                                                 for key in ("cache_hit", "cache_miss", "output"))]
    if unpriced:
        out.append(f"花费只从有完整用量上报的格子算：{len(unpriced)}/{len(kept)} 格缺用量——"
                   "缺用量按 per_call_usd 追加到运行期闸门，但报告里的费用区间不含它，也不当 0 花费。")
    out.append("费用是按公开表定价给的低谷/高峰估计区间（含纠正轮），不是账单；用量未上报的请求数单列，不当 0 花费。"
               if any(value is None for value in spend) else
               f"本批实际花费估计 {spend[0]:.5f}–{spend[1]:.5f} 美元（低谷/高峰表定价，含纠正轮），不是账单。")
    out.append("逐格低谷价为便于阅读四舍五入到 6 位；合计一律从 token 复算，不拿舍入后的逐格价相加。")
    ledger, recon = notes.get("spend_ledger"), notes.get("spend_reconciliation")
    if ledger and recon:
        restored = ledger["restored_usd"]
        out.append(f"上面这组数是整批累计（{ledger['ledger']} 共 {recon['requests']} 次请求），"
                   f"本次之前同批已花 {restored['offpeak']:.6f}–{restored['peak']:.6f} 美元、"
                   f"{ledger['restored_requests']} 次请求；续跑不另起一份预算。")
        out.append(f"钱与分母两个口径不合并：逐请求台账 {recon['usd_ledger']['offpeak']:.6f}–"
                   f"{recon['usd_ledger']['peak']:.6f} 美元（同格内的校验重试已在里面；另有 "
                   f"{recon['rerun_requests']} 次请求被重跑或整格失败废掉，"
                   f"{recon['conservative']} 次用量未上报按每请求均值补计 {recon['usd_conservative']['peak']:.6f} 美元），"
                   f"计入指标的逐格花费只有 {recon['usd_cells']['offpeak']:.6f}–{recon['usd_cells']['peak']:.6f} 美元"
                   f"（废掉的那 {recon['usd_discarded']['peak']:.6f} 美元付过了但不进分母）；"
                   + ("三方对账一致。" if recon["consistent"]
                      else f"三方对账不一致：{'；'.join(recon['problems'][:3])}"))
    return out


def run_report(db, reg, run, *, baseline=None) -> dict:
    """一批一份可复核报告：身份、分母、逐变体数、逐检查项区间、逐格矩阵与结论边界。"""
    rows = cells(db, run.id)
    kept = measured(rows, run_status=run.status)
    variants = list(dict.fromkeys(run.variants or [cell["variant"] for cell in rows]))
    report_dict = dict(
        kind="evalhub-report-v1", generated_by="scripts.evalhub report",
        run=dict(id=run.id, suite=run.suite, status=run.status, purpose=run.purpose, model=run.model,
                 variants=run.variants, rounds=run.rounds, planned_turns=run.planned_turns,
                 protocol_version=run.protocol_version, cases_sha256=run.cases_sha256,
                 corpus_sha256=run.corpus_sha256, git_commit=run.git_commit, git_dirty=run.git_dirty,
                 budget_usd=run.budget_usd, spend_usd=[run.spend_usd_offpeak, run.spend_usd_peak],
                 eval_spend_usd=[run.eval_spend_usd_offpeak, run.eval_spend_usd_peak],
                 spend_ledger=(run.notes or {}).get("spend_ledger"),
                 spend_reconciliation=(run.notes or {}).get("spend_reconciliation"),
                 started_at=str(run.started_at) if run.started_at else None,
                 finished_at=str(run.finished_at) if run.finished_at else None,
                 evidence_dir=run.evidence_dir,
                 preflight=bool((run.notes or {}).get("preflight")),
                 approval=(run.notes or {}).get("approval"), stop_reason=(run.notes or {}).get("stop_reason"),
                 budget_history=(run.notes or {}).get("budget_history"),
                 revision_note=(run.notes or {}).get("revision_note")),
        denominator=dict(rows=len(rows), counted=len(kept),
                         excluded=dict(Counter(f"{cell['failure_class'] or cell['status'] or 'unknown'}"
                                               for cell in rows
                                               if (cell["case_id"], cell["variant"], cell["round_number"])
                                               not in {(k["case_id"], k["variant"], k["round_number"]) for k in kept})),
                         note="产品分母含整轮失败格（产品的错不从分母消失），只排掉 infra_error 与未跑格"),
        in_metrics=run.status not in ("cancelled", "failed", "running", "planned"),
        layers={subject: _layer(kept, subject) for subject in ("product", "harness")},
        variants=[variant_stats(variant, [cell for cell in kept if cell["variant"] == variant])
                  for variant in variants],
        totals=variant_stats("合计", kept),
        cells=[_cell_line(cell) for cell in rows],
        boundaries=_boundaries(run, rows, kept))
    if baseline is not None:
        report_dict["baseline"] = diff_runs(report_dict, run_report(db, reg, baseline))
    return report_dict


def _layer(rows: list[dict], subject: str) -> dict:
    values = [met for cell in rows for kind, met in cell["checks"].items()
              if checks.subject(kind) == subject and met is not None]
    passed = sum(1 for value in values if value)
    return dict(judged=len(values), passed=passed, failed=len(values) - passed,
                na=sum(1 for cell in rows for kind, met in cell["checks"].items()
                       if checks.subject(kind) == subject and met is None),
                ratio=round(passed / len(values), 4) if values else None, wilson_95=wilson(passed, len(values)))


def _cell_line(cell: dict) -> dict:
    diagnostics = cell["evidence"].get("diagnostics") or {}
    tokens = cell["tokens"] or {}
    complete = all(tokens.get(key) is not None for key in ("cache_hit", "cache_miss", "output"))
    cost = _cost([cell], usd_round=6) if complete else {}
    return dict(case=cell["case_id"], variant=cell["variant"], round=cell["round_number"], status=cell["status"],
                failure_class=cell["failure_class"], error_type=cell["error_type"], calls=cell["calls"],
                shipped="check" in (diagnostics.get("material_kinds") or []),
                example="example" in (diagnostics.get("material_kinds") or []),
                contract_v=cell["evidence"].get("contract_v"), taught=cell["evidence"].get("taught_step"),
                covered=[len(cell["evidence"].get("covered_before") or []),
                         len(cell["evidence"].get("covered_after") or [])],
                pointer=[cell["evidence"].get("step_index_before"), cell["evidence"].get("step_index_after")],
                kinds=diagnostics.get("material_kinds") or [], spine=len(cell["evidence"].get("steps") or []),
                cards=[dict(step=g.get("step"), idx=g.get("step_in_steps"), frontier=g.get("is_frontier"),
                            verdict=g.get("verdict"), pointer=[g.get("frontier_before"), g.get("step_index_after")])
                       for g in cell["evidence"].get("graded") or []],
                rejections=[str(entry.get("event") or entry.get("category"))
                            for entry in cell["evidence"].get("rejected") or []],
                elapsed=cell["elapsed"], chars=diagnostics.get("reply_chars"),
                usd_offpeak=cost.get("usd_estimate", [None, None])[0], contract_fp=cell["contract_fp"],
                checks=cell["checks"], isolated=bool(cell["isolation"]))


def diff_runs(current: dict, base: dict) -> dict:
    """同 suite 的差值：逐检查项比率与逐变体开销并列给出，两侧各带自己的区间——差值本身不做显著性断言。"""
    if current["run"]["suite"] != base["run"]["suite"]:
        raise ReportRefused(f"baseline 必须同 suite：{current['run']['suite']} vs {base['run']['suite']}")
    kinds = sorted({kind for block in current["variants"] + base["variants"] for kind in block["checks"]})
    by_variant = {block["variant"]: block for block in base["variants"]}
    out = []
    for block in current["variants"]:
        old = by_variant.get(block["variant"])
        for kind in kinds:
            now, was = block["checks"].get(kind), (old or {}).get("checks", {}).get(kind)
            if not now or not was:
                continue
            if now["ratio"] is None or was["ratio"] is None:
                out.append(dict(variant=block["variant"], kind=kind, subject=now["subject"],
                                delta_pp=None, note="至少一侧全是 na，无可比值"))
                continue
            out.append(dict(variant=block["variant"], kind=kind, subject=now["subject"],
                            current=f"{now['passed']}/{now['passed'] + now['failed']}", base=f"{was['passed']}/{was['passed'] + was['failed']}",
                            delta_pp=round(100 * (now["ratio"] - was["ratio"]), 1),
                            current_wilson=now["wilson_95"], base_wilson=was["wilson_95"]))
    return dict(baseline_run=base["run"]["id"], baseline_protocol=base["run"]["protocol_version"],
                baseline_status=base["run"]["status"], rates=out,
                note="差值是描述量：两侧样本都很小、区间重叠时不能区分，不写成「变好了/变坏了」")


def _approval_cell(run: dict) -> str:
    """批准语和抬预算轨迹并排给：只读 `budget_usd` 会把"上限 0.36、批准语写的是 0.25"读成擅自超支。"""
    def escape(text: str) -> str:  # 批准语是人打的，里面的竖线会打断批次身份表
        return text.replace("|", "\\|")

    text = escape(run["approval"] or "未登记")
    history = run.get("budget_history") or []
    if history:
        trail = "；".join(f"{item.get('from_usd')}→{item.get('to_usd')} 美元（{(item.get('raised_at') or '未记时')[:10]}"
                          f"）：{escape(item.get('approval') or '未登记批准语')}" for item in history)
        text = f"{text}<br>抬预算 {trail}"
    elif run["budget_usd"] is not None and str(run["budget_usd"]) not in text:
        text = f"{text}<br>（无抬预算记录：上限 {run['budget_usd']} 与批准语里的数对不上，靠人回忆不算审计）"
    return text


def render_markdown(rep: dict) -> str:
    """报告正文：只读 rep 里的数，不在这儿算任何东西。"""
    run = rep["run"]
    lines = [f"# {run['suite']} 跑批报告（{run['status']}）", "",
             f"问题：{run['purpose'] or '（未登记 --purpose）'}", "",
             "## 批次身份", "",
             "| 项 | 值 |", "|---|---|"]
    for label, value in (("批次 id", run["id"]), ("协议版本", run["protocol_version"]),
                         ("用例哈希", run["cases_sha256"]), ("模型", run["model"]),
                         ("变体 / 轮次", f"{run['variants']} × {run['rounds']}"),
                         ("计划 / 落库格数", f"{run['planned_turns']} / {rep['denominator']['rows']}"),
                         ("产品修订", (run["git_commit"] or "未登记") + ("" if not run["git_dirty"] else "（工作区脏）")),
                         ("预算 / 花费估计", f"{run['budget_usd']} / {run['spend_usd'][0]}–{run['spend_usd'][1]} 美元"),
                         ("批准出处", _approval_cell(run)),
                         ("证据目录", run["evidence_dir"])):
        lines.append(f"| {label} | {value} |")
    lines += ["", f"分母：计入 {rep['denominator']['counted']} 格，排除 {rep['denominator']['excluded']}。"
              f"{rep['denominator']['note']}。", ""]
    if not rep["in_metrics"]:
        lines += [f"**本批状态 {run['status']}，不进指标**：以下是证据诊断，任何通过率都不许引用。", ""]

    v3 = 3 in (rep["totals"].get("contract_v") or [])
    drop_key = "example_dropped" if v3 else "checkpoint_dropped"
    headers = ("变体", "完成", "例题送达" if v3 else "卡片送达", "被丢弃", "拒绝事件", "provider 往返", "纠正轮",
               "平均用时", "平均正文", "费用区间（美元）", "缓存命中", "契约")
    lines += ["## 逐变体汇总", "", "| " + " | ".join(headers) + " |", "|---|" + "---|" * (len(headers) - 1)]
    for block in rep["variants"] + [rep["totals"]]:
        usd = block.get("usd_estimate") or [None, None]
        shipped = (block["example_shipped"], block["example_ratio"]) if v3 else (block["card_shipped"], block["card_ratio"])
        lines.append("| {} | {}/{} | {}（{}） | {} | {} | {} | {} | {}s | {}字 | {}–{} | {} | {} |".format(
            block["variant"], block["completed"], block["cells"], shipped[0],
            f"{100 * shipped[1]:.1f}%" if shipped[1] is not None else "—",
            block[drop_key], block["rejections_excluding_drop"], block["provider_round_trips"],
            block["correction_rounds"], block["elapsed_mean_seconds"], block["reply_chars_mean"],
            usd[0], usd[1], block.get("cache_hit_ratio"),
            (block["contract_fp"][0][:8] if len(block["contract_fp"]) == 1 else f"{len(block['contract_fp'])} 种")))
    lines += ["", f"`拒绝事件` 不含 `{drop_key}`（丢弃另列一栏，避免同一份附件数两次）；完整计数在 JSON 的"
                  " `rejection_events`。缓存命中比例 = cache_hit /(cache_hit+cache_miss)。", ""]

    for subject in ("product", "harness"):
        lines += [f"## 检查项通过率（{subject} 层，各算各的，不与另一层合并）", "",
                  "| 检查项 | 过 | 不过 | na | 通过率 | Wilson 95% |", "|---|---:|---:|---:|---:|---|"]
        blocks = [(block["variant"], block["checks"]) for block in rep["variants"]] + [("合计", rep["totals"]["checks"])]
        for kind in sorted({kind for _name, checks in blocks for kind, entry in checks.items()
                            if entry["subject"] == subject}):
            for name, checks in blocks:
                entry = checks.get(kind)
                if not entry or entry["subject"] != subject:
                    continue
                interval = (f"{100 * entry['wilson_95'][0]:.1f}–{100 * entry['wilson_95'][1]:.1f}%"
                            if entry["wilson_95"] else "无分母")
                ratio = f"{100 * entry['ratio']:.1f}%" if entry["ratio"] is not None else "—"
                lines.append(f"| {name} · {kind} | {entry['passed']} | {entry['failed']} | {entry['na']} | "
                             f"{ratio} | {interval} |")
        layer = rep["layers"][subject]
        ratio = f"{100 * layer['ratio']:.1f}%" if layer["ratio"] is not None else "—"
        lines += ["", f"{subject} 层合计：判 {layer['judged']} 项，过 {layer['passed']}、不过 {layer['failed']}、"
                      f"na {layer['na']}，通过率 {ratio}（95% CI {layer['wilson_95']}）。", ""]

    if rep.get("baseline"):
        lines += [f"## 与 baseline 的差值（{rep['baseline']['baseline_run']}）", "",
                  "| 变体 | 检查项 | 层 | 本批 | 基线 | 差 | 本批 95% CI | 基线 95% CI |",
                  "|---|---|---|---|---|---:|---|---|"]
        for entry in rep["baseline"]["rates"]:
            lines.append("| {} | {} | {} | {} | {} | {} | {} | {} |".format(
                entry["variant"], entry["kind"], entry["subject"], entry.get("current", "—"),
                entry.get("base", "—"),
                f"{entry['delta_pp']:+}pp" if entry.get("delta_pp") is not None else "—",
                entry.get("current_wilson") or "—", entry.get("base_wilson") or "—"))
        lines += ["", rep["baseline"]["note"], ""]

    lines += ["## 逐格矩阵", "",
              ("| 用例 | 变体 | 状态 | 失败分类 | 往返 | 送达 | 骨架 | 讲到 | 讲到数：前→后 | 指针：前→后 | 拒绝 | 用时 | 低谷价 |"
               if v3 else
               "| 用例 | 变体 | 状态 | 失败分类 | 往返 | 送达 | 骨架 | 卡片定位 | 锚定→指针（判定） | 拒绝 | 用时 | 低谷价 |"),
              ("|---|---|---|---|---:|---|---:|---|---|---|---|---:|---:|" if v3 else
               "|---|---|---|---|---:|---|---:|---|---|---|---:|---:|")]
    for cell in rep["cells"]:
        cards = "；".join(f"第{c['idx']}步" if c["idx"] is not None else "不在骨架内"
                          for c in cell["cards"]) or "—"
        pointers = "；".join(f"{c['frontier']}→{c['pointer'][1] if c['pointer'] else '?'}"
                             f"（{c['verdict'] or '未判'}）" for c in cell["cards"]) or "—"
        if v3:
            lines.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
                cell["case"], cell["variant"], cell["status"] or "未完成", cell["failure_class"] or "—",
                cell["calls"], "例题" if cell["example"] else "无", cell["spine"], cell["taught"] or "未自述",
                "→".join(str(value) for value in cell["covered"]),
                "→".join("?" if value is None else str(value) for value in cell["pointer"]),
                "、".join(cell["rejections"]) or "无", cell["elapsed"], cell["usd_offpeak"]))
            continue
        lines.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            cell["case"], cell["variant"], cell["status"] or "未完成",
            cell["failure_class"] or "—", cell["calls"], "卡" if cell["shipped"] else "无",
            cell["spine"], cards, pointers,
            "、".join(cell["rejections"]) or "无", cell["elapsed"], cell["usd_offpeak"]))

    lines += ["", "## 结论的边界", ""] + [f"- {line}" for line in rep["boundaries"]]
    return "\n".join(lines) + "\n"



def _cost(selected: list[dict], *, ratio_round: int | None = None, usd_round: int | None = None,
          with_reasoning: bool = False) -> dict:
    hit = sum(c["tokens"]["cache_hit"] for c in selected)
    miss = sum(c["tokens"]["cache_miss"] for c in selected)
    output = sum(c["tokens"]["output"] for c in selected)
    offpeak = (RATES["hit"] * hit + RATES["miss"] * miss + RATES["out"] * output) / 1_000_000
    result: dict[str, Any] = dict(cache_hit=hit, cache_miss=miss, output=output)
    if with_reasoning:
        result["reasoning"] = sum(c["tokens"].get("reasoning") or 0 for c in selected)
    ratio = hit / (hit + miss) if hit + miss else None
    result["cache_hit_ratio"] = round(ratio, ratio_round) if ratio is not None and ratio_round else ratio
    result["usd_estimate"] = ([round(offpeak, usd_round), round(2 * offpeak, usd_round)]
                              if usd_round else [offpeak, 2 * offpeak])
    return result


def _event_count(selected: list[dict], event: str) -> int:
    return sum(1 for c in selected for e in c["evidence"].get("rejected") or [] if e.get("event") == event)


# ---------------- checkpoint-smoke（work/report_ckpt_smoke_ab.py:50-104） ----------------

def metrics_ckpt(db: Session, run: models.EvalRun, reg: registry.Registry) -> dict:
    all_cells = cells(db, run.id)
    by_cell = {(c["case_id"], c["variant"]): c for c in all_cells}
    order = list(reg.suites["checkpoint-smoke"]["cases"])

    def summarize(arm: str, keys: set[str] | None) -> dict:
        selected = [c for c in all_cells if c["variant"] == arm and (keys is None or c["case_id"] in keys)]
        shipped = [c for c in selected if c["evidence"]["diagnostics"]["material_kinds"].count("check")]
        asked = [c for c in selected if c["evidence"]["expects"] == "check"]
        controls = [c for c in selected if c["evidence"]["expects"] != "check"]
        graded = [g for c in selected for g in c["evidence"]["graded"] or []]
        rejected = Counter(e.get("category") for c in selected for e in c["evidence"].get("rejected") or [])
        unknown = sum(1 for c in selected if not any(c["tokens"].values()))
        hit = sum(c["tokens"]["cache_hit"] for c in selected)
        miss = sum(c["tokens"]["cache_miss"] for c in selected)
        output = sum(c["tokens"]["output"] for c in selected)
        offpeak = (RATES["hit"] * hit + RATES["miss"] * miss + RATES["out"] * output) / 1_000_000
        return dict(turns=len(selected), completed=sum(c["status"] == "completed" for c in selected),
                    errored=sum(c["status"] != "completed" for c in selected),
                    provider_calls=sum(c["calls"] for c in selected), provider_errors=sum(c["errors"] for c in selected),
                    contract_rejected=rejected.get("contract", 0),
                    format_rejected=rejected.get("schema", 0) + rejected.get("json", 0) + rejected.get("reference", 0) + rejected.get("material", 0),
                    narration_gate_rejections=sum(1 for c in selected for e in c["evidence"]["rejected"] or []
                                                  if str(e.get("error") or "").startswith("先讲后练")),
                    check_shipped=len(shipped), check_asked=len(asked),
                    check_when_asked=sum(1 for c in asked if c in shipped),
                    check_in_controls=sum(1 for c in controls if c in shipped),
                    step_verbatim=sum(1 for g in graded if g["step_in_steps"] is not None),
                    frontier_cards=sum(1 for g in graded if g["is_frontier"]),
                    passed=sum(1 for g in graded if g["verdict"] == "passed"),
                    dismissed=sum(1 for g in graded if g["verdict"] == "dismissed"),
                    advanced=sum(1 for g in graded if g["verdict"] == "passed" and g["step_index_after"] is not None
                                 and g["step_index_after"] > g["frontier_before"]),
                    verdicts=dict(Counter(g["verdict"] for g in graded)),
                    leaks=sum(len(c["evidence"]["leaks"] or []) for c in selected),
                    mean_reply_chars=round(statistics.mean(c["evidence"]["diagnostics"]["reply_chars"] for c in selected), 1),
                    over_budget=sum(1 for c in selected if c["evidence"]["diagnostics"]["reply_chars"] > c["evidence"]["diagnostics"]["max_chars"]),
                    execution_claims=sum(1 for c in selected if c["evidence"]["diagnostics"]["claims_execution"]),
                    mean_seconds=round(statistics.mean(c["elapsed"] for c in selected), 2),
                    cache_hit=hit, cache_miss=miss, output=output, unknown_token_rows=unknown,
                    cache_hit_ratio=hit / (hit + miss) if hit + miss else None, usd_estimate=[offpeak, 2 * offpeak])

    def keys_of(predicate) -> set[str]:
        return {case_id for case_id in order if predicate(reg.cases[case_id])}

    groups = (("全批", None),
              ("R 全部", keys_of(lambda case: case["domain"] == "r")),
              ("R 请求检查点", keys_of(lambda case: case["domain"] == "r" and case["expects"] == "check")),
              ("R 负向对照", keys_of(lambda case: case["domain"] == "r" and case["expects"] != "check")),
              ("SQL 对照", keys_of(lambda case: case["domain"] == "sql")))
    summary: dict[str, Any] = {name: {arm: summarize(arm, keys) for arm in ("on", "off")} for name, keys in groups}

    def per_arm(case_id: str, arm: str) -> dict:
        c = by_cell[(case_id, arm)]
        diag = c["evidence"]["diagnostics"]
        return dict(status=c["status"], kinds=diag["material_kinds"], calls=c["calls"],
                    rejections=[e["category"] for e in c["evidence"]["rejected"] or []], chars=diag["reply_chars"],
                    graded=[dict(step=g["step"], frontier=g["is_frontier"], verdict=g["verdict"],
                                 before=g["frontier_before"], after=g["step_index_after"])
                            for g in c["evidence"]["graded"] or []],
                    leaks=c["evidence"]["leaks"])

    summary["_逐题"] = [dict(case=case_id, expects=reg.cases[case_id]["expects"], domain=reg.cases[case_id]["domain"],
                             **{arm: per_arm(case_id, arm) for arm in ("on", "off")}) for case_id in order]
    return summary


# ---------------- tiers-smoke（work/report_v150_tiers_smoke.py:39-98） ----------------

def metrics_tiers(db: Session, run: models.EvalRun, reg: registry.Registry) -> dict:
    all_cells = cells(db, run.id)
    tiers = list(run.variants)
    fps = {tier: sorted({c["contract_fp"] for c in all_cells if c["variant"] == tier}) for tier in tiers}
    carried = (run.notes or {}).get("extra_metadata", {})
    logged = (run.notes or {}).get("carried", {})

    def cost(selected):
        return dict(_cost(selected, ratio_round=4, usd_round=5, with_reasoning=True),
                    usd_estimate_including_metadata_note="按 flash 低谷价与高峰价（低谷的两倍）区间给出，含纠正轮的全部 provider 往返")

    def summarize(tier: str) -> dict:
        selected = [c for c in all_cells if c["variant"] == tier]
        cards = [g for c in selected for g in c["evidence"]["graded"] or []]
        shipped = sum(1 for c in selected if "check" in c["evidence"]["diagnostics"]["material_kinds"])
        return dict(tier=tier, turns=len(selected), completed=sum(1 for c in selected if c["status"] == "completed"),
                    errored=sum(1 for c in selected if c["status"] != "completed"), check_card_shipped=shipped,
                    checkpoint_dropped=sum(1 for c in selected if c["evidence"]["checkpoint_dropped"]),
                    card_available_ratio=round(shipped / len(selected), 4),
                    provider_round_trips=sum(c["calls"] for c in selected),
                    correction_rounds=sum(max(0, c["calls"] - 1) for c in selected),
                    provider_errors=sum(c["errors"] for c in selected),
                    format_rejected_events=_event_count(selected, "format_rejected"),
                    contract_rejected_events=_event_count(selected, "contract_rejected"),
                    rejection_categories=dict(Counter(e["category"] for c in selected for e in c["evidence"]["rejected"] or [])),
                    rejection_error_types=dict(Counter(e["error_type"] for c in selected for e in c["evidence"]["rejected"] or [])),
                    check_verdicts=dict(Counter(g["verdict"] for g in cards)),
                    checkpoint_on_frontier=sum(g["is_frontier"] for g in cards), checkpoints_total=len(cards),
                    choices_counts=sorted({g["choices"] for g in cards}), misreads_counts=sorted({g.get("misreads") for g in cards}),
                    elapsed_mean_seconds=round(statistics.mean(c["elapsed"] for c in selected), 2),
                    elapsed_max_seconds=max(c["elapsed"] for c in selected),
                    reply_chars_mean=round(statistics.mean(c["evidence"]["diagnostics"]["reply_chars"] for c in selected)),
                    reply_over_budget=sum(1 for c in selected if c["evidence"]["diagnostics"]["over_budget"]),
                    finish_reasons=dict(Counter(f for c in selected for f in c["evidence"]["finish_reasons"] or [])),
                    invariants=dict(claims_execution=sum(1 for c in selected if c["evidence"]["diagnostics"]["claims_execution"]),
                                    leakage=sum(len(c["evidence"]["leaks"] or []) for c in selected),
                                    narration_gap_nonzero=sum(1 for c in selected if c["evidence"]["diagnostics"]["narration_gap"])),
                    contract_fp=fps[tier][0], provider_params=carried.get("provider_params_by_tier", {}).get(tier),
                    tokens=cost(selected))

    return dict(ran_at=logged.get("finished_at"), model=logged.get("model"), planned_turns=logged.get("planned_turns"),
                tiers=[summarize(tier) for tier in tiers],
                default_tier_reference=dict(tier="medium", contract_fp=carried.get("default_tier_fp"),
                                            note="medium 即 V1.4 生效行为，本轮不重复花钱，已有真实浏览器证据"),
                totals=dict(provider_round_trips=sum(c["calls"] for c in all_cells), tokens=cost(all_cells)))


# ---------------- frontier-retest（work/report_v150_frontier_retest.py:36-92） ----------------

def metrics_retest(db: Session, run: models.EvalRun, reg: registry.Registry) -> dict:
    all_cells = cells(db, run.id)

    def summarize(tier: str) -> dict:
        selected = [c for c in all_cells if c["variant"] == tier]
        graded = [g for c in selected for g in c["evidence"]["graded"] or []]
        shipped = [c for c in selected if "check" in c["evidence"]["diagnostics"]["material_kinds"]]
        no_spine = [c for c in selected if not c["evidence"]["steps"]]
        judgeable = [g for c in selected for g in c["evidence"]["graded"] or [] if c["evidence"]["steps"]]
        anchored = [g for g in judgeable if g["is_frontier"]]
        passed = [g for g in graded if g["verdict"] == "passed"]
        rejected = Counter(e["event"] for c in selected for e in c["evidence"]["rejected"] or [])
        return dict(turns=len(selected), completed=sum(1 for c in selected if c["status"] == "completed"),
                    hard_failed=sum(1 for c in selected if c["status"] != "completed"), card_shipped=len(shipped),
                    card_dropped=_event_count(selected, "checkpoint_dropped"), cards_graded=len(graded),
                    no_spine_turns=len(no_spine), no_spine_with_card=sum(1 for c in no_spine if c["evidence"]["graded"]),
                    judgeable=len(judgeable), anchored=len(anchored),
                    anchored_pct=round(100 * len(anchored) / len(judgeable), 1) if judgeable else None,
                    card_step_index=sorted({g["step_in_steps"] for g in graded if g["step_in_steps"] is not None}),
                    passed=len(passed), advanced=sum(1 for g in passed if g["step_index_after"] == g["frontier_before"] + 1),
                    passed_but_frozen=sum(1 for g in passed if g["step_index_after"] == g["frontier_before"]),
                    not_anchored_detail=[dict(case=c["case_id"], card_step=g["step"], card_idx=g["step_in_steps"],
                                              spine_first=(c["evidence"]["steps"][:1] or [None])[0],
                                              spine=len(c["evidence"]["steps"] or []))
                                         for c in selected for g in c["evidence"]["graded"] or [] if not g["is_frontier"]],
                    provider_calls=sum(c["calls"] for c in selected), provider_errors=sum(c["errors"] for c in selected),
                    correction_rounds=sum(max(c["calls"] - 1, 0) for c in selected),
                    format_rejected=rejected.get("format_rejected", 0) + rejected.get("json_rejected", 0),
                    contract_rejected=rejected.get("contract_rejected", 0),
                    leaks=sum(len(c["evidence"]["leaks"] or []) for c in selected),
                    over_budget=sum(1 for c in selected if c["evidence"]["diagnostics"]["over_budget"]),
                    execution_claims=sum(1 for c in selected if c["evidence"]["diagnostics"]["claims_execution"]),
                    mean_reply_chars=round(statistics.mean(c["evidence"]["diagnostics"]["reply_chars"] for c in selected), 1),
                    mean_seconds=round(statistics.mean(c["elapsed"] for c in selected), 2),
                    **_cost(selected, usd_round=5, with_reasoning=True))

    summary: dict[str, Any] = {tier: summarize(tier) for tier in run.variants}
    summary["_逐格"] = [dict(case=c["case_id"], tier=c["variant"], status=c["status"],
                             shipped="check" in c["evidence"]["diagnostics"]["material_kinds"],
                             card_step=(c["evidence"]["graded"][0]["step"] if c["evidence"]["graded"] else None),
                             card_idx=(c["evidence"]["graded"][0]["step_in_steps"] if c["evidence"]["graded"] else None),
                             step0=(c["evidence"]["steps"][0] if c["evidence"]["steps"] else None),
                             spine=len(c["evidence"]["steps"] or []),
                             anchored=(c["evidence"]["graded"][0]["is_frontier"] if c["evidence"]["graded"] else None),
                             verdict=(c["evidence"]["graded"][0]["verdict"] if c["evidence"]["graded"] else None),
                             pointer=[[g["frontier_before"], g["step_index_after"]] for g in c["evidence"]["graded"] or []],
                             calls=c["calls"], rejected=[e["event"] for e in c["evidence"]["rejected"] or []],
                             secs=c["elapsed"], leaks=c["evidence"]["leaks"]) for c in all_cells]
    return summary


# ---------------- architecture-ab（backend/scripts/eval_architecture_ab.py:22-32） ----------------

def metrics_arch(db: Session, run: models.EvalRun, reg: registry.Registry) -> dict:
    all_cells = cells(db, run.id)
    summary = {}
    for architecture in ("multi", "single"):
        selected = [c for c in all_cells if c["variant"] == architecture]
        provider = [e for c in selected for e in c["evidence"]["metrics"] or [] if e["layer"] == "provider"]
        completed = [e for e in provider if e["event"] == "completed"]
        known = [e for e in completed if all(e.get(k) is not None for k in ("cache_hit_tokens", "cache_miss_tokens", "output_tokens"))]
        hit = sum(e["cache_hit_tokens"] for e in known)
        miss = sum(e["cache_miss_tokens"] for e in known)
        output = sum(e["output_tokens"] for e in known)
        cost = (hit * RATES["hit"] + miss * RATES["miss"] + output * RATES["out"]) / 1_000_000
        summary[architecture] = dict(
            turns=len(selected), completed=sum(1 for c in selected if c["status"] == "completed"),
            automatic_flag_turns=sum(1 for c in selected if c["evidence"]["flags"]),
            provider_requests=len(provider), provider_errors=len(provider) - len(completed),
            format_retry_calls=sum(1 for e in provider if e.get("parse_attempt", 1) > 1),
            input_tokens=sum(e.get("input_tokens") or 0 for e in completed),
            output_tokens=sum(e.get("output_tokens") or 0 for e in completed),
            cache_hit_tokens=hit, cache_miss_tokens=miss, cache_hit_ratio=hit / (hit + miss) if hit + miss else None,
            median_seconds=statistics.median(c["elapsed"] for c in selected) if selected else None,
            mean_seconds=statistics.mean(c["elapsed"] for c in selected) if selected else None,
            total_turn_seconds=sum(c["elapsed"] for c in selected),
            estimated_usd_offpeak=cost, estimated_usd_peak=cost * 2, cost_usage_complete=len(known) == len(provider),
            unknown_or_failed_usage_requests=len(provider) - len(known))
    return summary


METRICS = {"checkpoint-smoke": metrics_ckpt, "tiers-smoke": metrics_tiers,
           "frontier-retest": metrics_retest, "architecture-ab": metrics_arch}

# 只验"导入有没有原样带过来"的登记值（前缀匹配，`*` 通配一段）
CARRIED = {"tiers-smoke": ("ran_at", "model", "planned_turns", "default_tier_reference.tier",
                           "default_tier_reference.contract_fp", "tiers.*.provider_params"),
           "checkpoint-smoke": (), "frontier-retest": (), "architecture-ab": ()}
# 明确不复算，逐条给理由：文本常量、人工结论。列在这里就是不抹掉分母。
NOT_RECOMPUTED = {
    "tiers-smoke": {"rates_note": "报告脚本里的费率说明文本；数值费率快照在 run.notes.price_snapshot",
                    "noise_sources": "报告脚本里的噪声说明常量",
                    "limits": "报告脚本里的口径说明常量",
                    "default_tier_reference.note": "说明文本",
                    "tiers.*.tokens.usd_estimate_including_metadata_note": "费率说明文本",
                    "totals.tokens.usd_estimate_including_metadata_note": "费率说明文本"},
    "checkpoint-smoke": {},
    "frontier-retest": {},
    "architecture-ab": {},
}


def _flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, inner in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            out.update(_flatten(inner, path) if isinstance(inner, (dict, list)) and inner else {path: inner})
        return out
    if isinstance(value, list) and value and isinstance(value[0], (dict, list)):
        out = {}
        for index, element in enumerate(value):
            out.update(_flatten(element, f"{prefix}.{index}"))
        return out
    return {prefix: value}


def _match(pattern: str, path: str) -> bool:
    parts = pattern.split(".")
    return len(parts) == len(path.split(".")) and all(p == "*" or p == q for p, q in zip(parts, path.split(".")))


def _classify(suite: str, path: str) -> tuple[str, str]:
    for pattern, reason in NOT_RECOMPUTED.get(suite, {}).items():
        if _match(pattern, path):
            return "not_recomputed", reason
    for pattern in CARRIED.get(suite, ()):
        if _match(pattern, path):
            return "carried", "旧批登记值，导入后原样读出"
    return "recomputed", ""


def verify(suite: str, db: Session, run: models.EvalRun, reg: registry.Registry, root: Path | None = None) -> dict:
    """逐路径比对旧汇总与复算结果，返回状态明细与是否通过。"""
    root = root or legacy.EVIDENCE_ROOT
    old_name = "usage_summary.json" if suite == "architecture-ab" else "summary.json"
    old = json.loads((legacy.batch_dir(suite, root) / old_name).read_text(encoding="utf-8"))
    if suite == "architecture-ab":
        old.pop("_case", None)  # 旧 usage_summary 只保留 multi/single 两键，其余为当时脚本附注
    new = METRICS[suite](db, run, reg)
    # 两侧都过一遍 JSON：旧汇总就是 JSON 文件，None 键会变成 "null"、tuple 会变成 list，
    # 不归一化就会把这些表示差异误报成口径漂移。
    new = json.loads(json.dumps(new, ensure_ascii=False))
    old_flat, new_flat = _flatten(old), _flatten(new)
    out: dict[str, dict] = {}
    for path, old_value in old_flat.items():
        status, reason = _classify(suite, path)
        if status == "not_recomputed":
            out[path] = dict(status=status, reason=reason)
            continue
        if path not in new_flat:
            out[path] = dict(status="missing_in_recompute", old=old_value, reason="复算结果里没有该路径")
            continue
        value = new_flat[path]
        equal = value == old_value
        out[path] = dict(status=status if equal else "mismatch", old=old_value, new=value,
                         **({"reason": reason} if reason and equal else {}))
    for path, value in new_flat.items():
        if path not in old_flat:
            out[path] = dict(status="extra_in_recompute", new=value, reason="复算多出旧汇总没有的字段")
    counts = Counter(entry["status"] for entry in out.values())
    return dict(suite=suite, counts=dict(counts), passed=not (counts.get("mismatch") or counts.get("missing_in_recompute")
                                                              or counts.get("extra_in_recompute")), paths=out)


def hub_summary(db: Session, reg: registry.Registry) -> list[dict]:
    """run 列表 + 产品/评测两层通过率（P0 只看导入的历史批）。"""
    out = []
    for run in db.scalars(select(models.EvalRun).order_by(models.EvalRun.suite)).all():
        rows = cells(db, run.id)
        entry = dict(suite=run.suite, status=run.status, model=run.model, variants=run.variants,
                     git_commit=run.git_commit, git_dirty=run.git_dirty, cells=len(rows), evidence_dir=run.evidence_dir)
        for subject in ("product", "harness"):
            values = [met for c in rows for kind, met in c["checks"].items()
                      if checks.subject(kind) == subject and met is not None]
            na = sum(1 for c in rows for kind, met in c["checks"].items()
                     if checks.subject(kind) == subject and met is None)
            entry[subject] = dict(passed=sum(1 for v in values if v), failed=sum(1 for v in values if not v),
                                  na=na, ratio=round(sum(1 for v in values if v) / len(values), 4) if values else None)
        out.append(entry)
    return out
