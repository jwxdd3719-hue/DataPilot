"""从归档真实批 + 库里已校验的调用结果，重建 `evals/recordings/*.json`（0 请求 0 花费）。

只读：读 `outputs/<批>/results.json` 与本地 `learning_agent_calls` / 不做任何 provider 调用。
写成 `evalhub-recording-v1`，每条都带 provenance（来源、不可恢复项、被拒尝试的重建方式）
和 observed（真实批的产品侧可观测事实，回放置信度拿它对，不拿被检行自己对自己）。

    cd backend && .venv/Scripts/python.exe scripts/evalhub_recordings.py --suite frontier-retest
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.json_output import format_reason, parse_object  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.db import models as product  # noqa: E402
from app.db.base import SessionLocal  # noqa: E402
from evalhub import legacy, recordings, registry  # noqa: E402

FIELD_PATH = re.compile(r"字段不符合JSON Schema：([^：]+)：")


def clean(result: dict | None) -> dict | None:
    """去掉后端自己补的观测键（_sources/_retrievals/_modules），只留模型该回的那些字段。"""
    if result is None:
        return None
    return {key: value for key, value in result.items() if not key.startswith("_")}


def slot_of_rejection(detail: str) -> str | None:
    """拒绝理由里的字段路径能指出是哪一次调用：check/… 属授课，jobs/topic/steps 属规划。"""
    match = FIELD_PATH.search(detail or "")
    path = match.group(1) if match else ""
    if path.split(".")[0] in ("check", "exercise", "reply", "example", "study_card", "summary", "mode",
                              "topic", "primary_domain", "source_ids"):
        return "single_teach"
    if path.split(".")[0] in ("jobs", "steps", "scope", "needs_clarification", "new_problem", "known", "unknown"):
        return "single_prepare"
    return None


def truncate_misreads(payload: dict) -> dict | None:
    """按归档的拒绝原因造一条会踩同一闸的应答：choices 与 misreads 数量差一。"""
    check = (payload or {}).get("check")
    if not check or len(check["choices"]) - 1 < 2:
        return None
    broken = json.loads(json.dumps(payload, ensure_ascii=False))
    broken["check"]["misreads"] = check["misreads"][:len(check["choices"]) - 1]
    return broken


def reason_of(payload: dict) -> str:
    from app.agents.single import UnifiedReply

    try:
        UnifiedReply.model_validate(payload)
    except (ValueError, TypeError) as exc:
        return format_reason(exc)[:200]
    return ""


def synth_attempts(accepted: dict, rejections: list[dict], gaps: list[str]) -> list[dict]:
    """先按拒绝原因造尝试，造不出就如实记 gap，不拿别的原因冒充。"""
    attempts = [dict(outcome="accepted", payload=accepted, provenance="stored_call_result")]
    head = []
    for event in rejections:
        detail = str(event.get("detail") or "")
        rebuilt = truncate_misreads(accepted) if "misreads 数量必须一致" in detail else None
        if rebuilt is None:
            gaps.append(f"被拒尝试未重建（{event.get('category')}/{detail[:40]}）：真实批这一趟的原因造不出来，"
                        "回放的拒绝事件会比归档少一条")
            continue
        if reason_of(rebuilt) != detail:
            gaps.append(f"被拒尝试未重建：重建后理由是「{reason_of(rebuilt)[:40]}」，归档是「{detail[:40]}」，逐字不等")
            continue
        parse_object(json.dumps(rebuilt, ensure_ascii=False))
        head.append(dict(outcome="rejected", payload=rebuilt, provenance="synthesized_from_archived_rejection",
                         rejection=dict(event=event.get("event"), category=event.get("category"),
                                        error_type=event.get("error_type"), parse_attempt=event.get("parse_attempt"),
                                        detail=detail)))
    return head + attempts


def observed_of(row: dict) -> dict:
    cards = []
    for card in row.get("graded") or []:
        cards.append({key: card.get(key) for key in ("step", "step_in_steps", "frontier_before", "is_frontier",
                                                     "choices", "misreads", "verdict", "step_index_after")})
    return dict(status=row.get("turn", {}).get("status"), provider_calls=row.get("provider_calls"),
                checkpoint_dropped=row.get("checkpoint_dropped"), steps=row.get("steps"),
                step_index_before=row.get("step_index_before"), cards=cards,
                material_kinds=sorted({item["kind"] for item in row.get("materials") or []}),
                reply_chars=len(row.get("turn", {}).get("reply") or ""),
                rejections=[{key: event.get(key) for key in ("event", "category", "error_type", "parse_attempt",
                                                             "detail")} for event in row.get("rejected") or []],
                llm_mode="real")


def build(suite: str, *, root: Path, out_dir: Path, reg: registry.Registry, only: str | None = None) -> dict:
    batch = legacy.batch_dir(suite, root)
    rows = json.loads((batch / "results.json").read_text(encoding="utf-8"))
    report = {"written": [], "skipped": [], "gaps": []}
    out_dir.mkdir(parents=True, exist_ok=True)
    for index, row in enumerate(rows):
        case_id = row["case"]
        if only and case_id != only:
            continue
        case = reg.cases.get(case_id)
        if case is None:
            report["skipped"].append(f"第 {index} 格 {case_id}：用例不在注册表里")
            continue
        if row["input"] != case["text"]:
            report["skipped"].append(f"第 {index} 格 {case_id}：归档题面与注册表不一致，先修用例再重建")
            continue
        variant = row.get("tier") or row.get("architecture") or row.get("arm")
        turn_id = (row.get("turn") or {}).get("id")
        with SessionLocal() as db:
            calls = db.scalars(select(product.LearningAgentCall).where(product.LearningAgentCall.turn_id == turn_id)
                               .order_by(product.LearningAgentCall.created_at)).all()
        by_slot = {call.slot: call for call in calls}
        missing = [slot for slot in ("single_prepare", "single_teach")
                   if slot in by_slot and (by_slot[slot].status != "completed" or by_slot[slot].result is None)]
        if len(missing) + sum(1 for slot in ("single_prepare", "single_teach") if slot not in by_slot) > 0:
            report["skipped"].append(f"第 {index} 格 {case_id}/{variant}：库里的调用结果不完整（{missing or '缺槽'}），"
                                     "回放需要两次调用的成品")
            continue
        gaps: list[str] = []
        recorded = []
        retrievals = (by_slot["single_teach"].result or {}).get("_retrievals") or []
        if not retrievals:
            gaps.append("库里没留下检索命中集：回放的引用闸只能依赖本轮重新检索的结果，KB 一增补就会拒掉归档应答")
        for call in calls:
            if call.slot not in recordings.SCHEMA_SLOTS:
                continue
            accepted = clean(call.result)
            rejections = [event for event in row.get("rejected") or []
                          if slot_of_rejection(str(event.get("detail"))) == call.slot]
            attempts = synth_attempts(accepted, rejections, gaps)
            expected_trips = int(call.llm_calls or 1)
            if len(attempts) < expected_trips:
                gaps.append(f"{call.slot}：库记 {expected_trips} 次 provider 往返，回放只造出 {len(attempts)} 次")
            recorded.append(dict(slot=call.slot, attempts=attempts))
        rid = recordings.recording_id(suite, case_id, variant, row["round"])
        payload = dict(kind=recordings.KIND, id=rid, suite=suite, case=case_id, variant=variant,
                       round=row["round"], expects=case["expects"], domain=case["domain"], action=case["action"],
                       student_text=case["text"], fidelity="stored_call_result",
                       provenance=dict(built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                       builder="scripts/evalhub_recordings.py",
                                       evidence=f"{batch.name}/results.json#{index}",
                                       turn_id=turn_id,
                                       source="learning_agent_calls.result：后端校验通过的模型输出，不是 provider 原始字节",
                                       raw_bytes_archived=False,
                                       stripped_keys=["_sources", "_retrievals", "_modules"],
                                       declared_gaps=[
                                           "provider 原始字符串（围栏、空白、键序、finish_reason、用量）不入库，"
                                           "回放把 accepted 应答重新序列化成 JSON",
                                           "回放不发请求，因此契约指纹、档位参数与用量三项判定只能记 na",
                                           "problem_id 每轮回放重新生成（normalize_plan 用 uuid），不是归档值",
                                           f"检索钉在本批归档的 {len(retrievals)} 路命中集上（retrievals 字段）："
                                           "重新检索会因教材库增补漂出不同片段集，引用闸会拒掉归档应答",
                                       ] + gaps,
                                       unreproducible=["被拒尝试的原文（只归档了拒绝理由）"]),
                       calls=recorded, retrievals=retrievals, observed=observed_of(row))
        problems = recordings.problems(payload, rid=rid) + recordings.cross_check(payload, reg)
        if problems:
            report["skipped"].append(f"第 {index} 格 {rid}：静态体检没过 → {problems[:3]}")
            continue
        recordings.path_for(rid, out_dir).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                                                     encoding="utf-8")
        report["written"].append(rid)
        report["gaps"] += [f"{rid}：{text}" for text in gaps]
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="重建 evalhub 确定性回放语料（只读，0 花费）")
    parser.add_argument("--suite", default="frontier-retest")
    parser.add_argument("--evidence-root", type=Path, default=legacy.EVIDENCE_ROOT)
    parser.add_argument("--out", type=Path, default=recordings.RECORDINGS_DIR)
    parser.add_argument("--case", default=None)
    parser.add_argument("--check-only", action="store_true", help="只跑盘上已有录音的静态体检")
    args = parser.parse_args()
    reg = registry.load()
    if reg.problems:
        print(f"注册表有问题，先修：{reg.problems[:3]}")
        return 2
    if args.check_only:
        issues, summary = recordings.check_all(reg, args.out)
        for text in issues:
            print(f"× {text}")
        print(json.dumps(summary, ensure_ascii=False))
        return 1 if issues else 0
    report = build(args.suite, root=args.evidence_root, out_dir=args.out, reg=reg, only=args.case)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["written"] and not report["skipped"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
