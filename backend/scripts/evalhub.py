"""评测中台 CLI（P0 建表与对账 + P1 跑批）。

用法（在 `backend/` 目录，读同一份 .env）：
    python -m scripts.evalhub db init
    python -m scripts.evalhub cases recycle --root <旧证据 outputs 目录>
    python -m scripts.evalhub cases check
    python -m scripts.evalhub import --suite all
    python -m scripts.evalhub verify --suite all --out storage/evalhub/verify.json
    python -m scripts.evalhub verify --suite frontier-retest --run <导入批的批次 id>   # 同 suite 多批时点名
    python -m scripts.evalhub report
    python -m scripts.evalhub report --run tiers-smoke --format md          # 单批报告：JSON 与 Markdown 都写
    python -m scripts.evalhub report --run <id> --baseline <id>            # 同 suite 差值；跨 suite 直接拒
    python -m scripts.evalhub run --suite tiers-smoke --variants off --dry-run
    python -m scripts.evalhub run --suite tiers-smoke --budget 0.10 --approval "V1.5.1 冒烟，用户批准 2026-11-22"
    python -m scripts.evalhub run --suite frontier-retest --cases checkpoint --dry-run  # 按整份用例文件点题
    python -m scripts.evalhub resume --run tiers-smoke            # 只重跑 infra_error 与未跑的格，累计花费从台账恢复
    python -m scripts.evalhub recordings check                    # 回放录音静态体检（读盘，0 花费）
    python -m scripts.evalhub run --suite frontier-retest --replay --cases r-missing-mean   # 回放批：归档应答代替请求

P3 的 `--replay` 只在 LLM_MODE=stub 下允许：应答取自 `evals/recordings/`，一次请求都不发，所以契约指纹、
档位参数与用量三项判定只能记 na；回放能对照的是产品侧事实（交付了什么材料、讲到哪一步、进度指针、拒绝事件）。
语料录于 v1 契约（检查点时代），v3 起卡片不再产出——逐格的复现边界由 `recordings.gate_status()` 声明。
录音由 `scripts/evalhub_recordings.py` 从已归档真实批加库里已校验的调用结果重建，口径见 evalhub/recordings.py 头部。

P0 全部 0 花费：只读已跑完的证据目录，不发任何模型请求。`--root` 指不到时可用 EVALHUB_EVIDENCE_ROOT 覆盖。
P1 的花费由三道闸把住：`.env` 的 LLM_MODE 不为 real 时只会落 preflight_stub 预演；real 时必须有 --budget 与
--approval，且 dry-run 估出的高峰花费超预算就直接拒跑。`run --dry-run` 只估不跑，也不写批次表（它不是一次测量）。
真实批另有一本逐请求台账 `<evidence_dir>/requests.jsonl`（口径见 evalhub/spend.py）：每一次发出的请求都记一行，
含校验重试与发出后失败的调用，缺用量按历史每请求均值补计；`--budget` 判的是整批累计（续跑先恢复同批已花的钱），
并在每次请求之前按高峰价最坏情形再判一次，超了就不发。`resume` 还会逐项核对批次冻结的协议、rubric/suite 哈希、
RAG 语料与来源指纹、逐请求台账——任一项不符或缺证据就在任何请求之前拒绝，要改条件请开新批。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from sqlalchemy import select

from evalhub import legacy, recordings, registry, report, runner, store


def _emit(payload, out: Path | None, text: str) -> None:
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(text, flush=True)


def _split(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _target_run(db, ref: str):
    """--run 可以写批次 id；写 suite 名时要求该 suite 只有一批，否则拒绝猜。"""
    run = db.scalar(select(store.EvalRun).where(store.EvalRun.id == ref))
    if run is not None:
        return run
    candidates = db.scalars(select(store.EvalRun).where(store.EvalRun.suite == ref)).all()
    return candidates[0] if len(candidates) == 1 else None


def _report_paths(out: Path | None, run) -> tuple[Path, Path]:
    """JSON 与 Markdown 都写，--out 给的是文件还是前缀都只留一个主名。"""
    base = out or Path("storage") / "evalhub" / f"report_{run.suite}_{run.id[:8]}"
    base = base.with_suffix("") if base.suffix in (".json", ".md") else base
    base.parent.mkdir(parents=True, exist_ok=True)
    return base.with_suffix(".json"), base.with_suffix(".md")


def _batch(db, reg, args) -> int:
    if len(store.existing_tables()) < 6:
        print("先跑 `db init` 建表", file=sys.stderr)
        return 2
    stale_kinds = store.missing_check_kinds()
    if stale_kinds:
        # 花钱批死在第一格落库之前才算对齐：跑完 60 格再炸约束，钱已经花了。
        print(f"eval_checks 的 kind 约束不认 {stale_kinds}：先跑 `db init` 对齐约束（只换约束，不删行）",
              file=sys.stderr)
        return 2
    source = None
    try:
        if args.command == "run":
            plan = runner.make_plan(reg, args.suite, db, variants=_split(args.variants), cases=_split(args.cases),
                                    rounds=args.rounds, limit=args.limit, budget=args.budget, approval=args.approval,
                                    purpose=args.purpose, evidence_root=args.root, on_date=args.on_date)
        else:
            given = [name for name, value in (("--variants", args.variants), ("--cases", args.cases),
                                              ("--rounds", args.rounds), ("--limit", args.limit)) if value not in (None, "")]
            if given:
                print(f"resume 不接受 {given}：续跑沿用批次已冻结的协议，要改条件就新跑一批", file=sys.stderr)
                return 2
            source = _target_run(db, args.run)
            if source is None:
                print(f"找不到唯一批次：{args.run}（同 suite 有多批时请用批次 id）", file=sys.stderr)
                return 2
            if args.budget is not None:
                # 唯一能在续跑时改的东西是"还允许再花多少"，且只能往上抬（D-EV-22）。
                try:
                    raised = runner.raise_budget(db, source, args.budget, args.approval)
                except runner.Refused as exc:
                    print(f"拒跑：{exc}", file=sys.stderr)
                    return 2
                print(f"批次 {raised['run_id']} 预算上限 {raised['from_usd']:.6f} → {raised['to_usd']:.6f} 美元"
                      f"（第 {raised['raises']} 次抬升，批准语进 notes.budget_history）；闸门仍判整批累计")
            plan = runner.plan_from_run(reg, source, db)
    except runner.Refused as exc:
        print(f"拒跑：{exc}", file=sys.stderr)
        return 2

    out = args.out or Path("storage") / "evalhub" / f"{plan.suite}_{plan.protocol_version}.json"
    estimated = plan.estimated or {}
    summary = (f"{plan.suite} {plan.planned_turns} 格，变体 {plan.variants}，llm_mode={plan.llm_mode}"
               f"{'（预演，0 花费）' if plan.preflight else ''}；"
               + (f"高峰估计 {estimated['usd_peak']:.4f} 美元 / 低谷 {estimated['usd_offpeak']:.4f}，"
                  f"预算 {plan.budget_usd}"
                  + (f"（{'、'.join(estimated['cross_era_variants'])} 无契约 v{estimated['contract_v']} 历史格，"
                     f"用混代均值，这条是下限）" if estimated.get("cross_era_variants") else "")
                  + "；" if plan.estimated else "估不出花费；")
               + (f"拒跑：{plan.refusal}" if plan.refusal else "闸门通过"))
    _emit(plan.as_dict(), out, summary)
    if plan.refusal:
        print(f"拒跑：{plan.refusal}", file=sys.stderr)
        return 2
    if args.dry_run:
        return 0

    skip: frozenset = frozenset()
    if source is not None:
        skip, retried = runner.resume_cells(db, source)
        if not retried:
            print(f"批次 {source.id} 没有需要重跑的格（库里的格齐了且不是 infra_error）")
            return 0
        print(f"续跑 {source.id}：重跑 {len(retried)} 格，其余 {len(skip)} 格沿用上段证据，例如 {retried[:6]}")
    replay = bool(getattr(args, "replay", False))
    if source is not None and (source.notes or {}).get("replay"):
        replay = True  # 续跑沿用批次冻结下来的回放方式，不重新选一次口径
    harness = runner.Harness(plan, reg, poll=args.poll, timeout=args.timeout, replay=replay)
    run = harness.execute(db, skip=skip)
    outcome = dict(run_id=run.id, suite=plan.suite, status=harness.status, executed=len(harness.rows),
                   planned=plan.planned_turns, stop_reason=harness.stop_reason,
                   spend_usd_offpeak=run.spend_usd_offpeak, spend_usd_peak=run.spend_usd_peak,
                   unknown_usage_events=harness.unknown_usage_events, evidence_dir=run.evidence_dir)
    _emit(outcome, out.parent / f"{run.id}.outcome.json", json.dumps(outcome, ensure_ascii=False))
    return 0 if harness.status == "completed" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=Path(os.environ.get("EVALHUB_EVIDENCE_ROOT", str(legacy.EVIDENCE_ROOT))))
    sub = parser.add_subparsers(dest="command", required=True)

    db = sub.add_parser("db")
    db.add_argument("action", choices=("init", "drop", "tables"))
    db.add_argument("--yes", action="store_true", help="drop 需要显式确认")

    cases = sub.add_parser("cases")
    cases.add_argument("action", choices=("check", "recycle"))
    cases.add_argument("--out", type=Path)

    imp = sub.add_parser("import")
    imp.add_argument("--suite", default="all")

    verify = sub.add_parser("verify")
    verify.add_argument("--suite", default="all")
    verify.add_argument("--run", help="同 suite 有多批时点名要复算哪一批（只配单个 --suite）")
    verify.add_argument("--out", type=Path)
    verify.add_argument("--all-paths", action="store_true", help="打印每一条路径的状态，默认只打印有问题的")

    rp = sub.add_parser("report")
    rp.add_argument("--out", type=Path)
    rp.add_argument("--run", help="批次 id 或 suite 名；不给则只出中台总览（P0 行为）")
    rp.add_argument("--baseline", help="同 suite 的对照批次；跨 suite 直接拒")
    rp.add_argument("--format", choices=("json", "md"), default="json", help="stdout 打哪种，文件两种都写")

    rec = sub.add_parser("recordings")
    rec.add_argument("action", choices=("check",), help="只体检 evals/recordings 里的录音，不发请求")
    rec.add_argument("--out", type=Path)

    run_parser = sub.add_parser("run")
    run_parser.add_argument("--suite", required=True)
    resume_parser = sub.add_parser("resume")
    resume_parser.add_argument("--run", required=True, help="批次 id，或 suite 名（该 suite 只有一批时）")
    for parser_ in (run_parser, resume_parser):
        parser_.add_argument("--variants", default="", help="逗号分隔；只能取该 suite 登记过的变体")
        parser_.add_argument("--cases", default="", help="逗号分隔：用例 id 或用例文件名（如 checkpoint）")
        parser_.add_argument("--rounds", type=int, help="只跑前 N 轮")
        parser_.add_argument("--limit", type=int, help="只跑前 N 格（试跑用）")
        parser_.add_argument("--budget", type=float, help="美元上限；real 模式必填，按高峰估计比较")
        parser_.add_argument("--approval", default="", help="批准的出处；real 模式必填")
        parser_.add_argument("--purpose", default="", help="这批要回答什么问题")
        parser_.add_argument("--date", dest="on_date", help="证据目录用的日期（默认今天）")
        parser_.add_argument("--dry-run", action="store_true", help="只给计划与费用区间，不发任何请求")
        parser_.add_argument("--replay", action="store_true",
                            help="拿 evals/recordings 里归档的应答代替请求（必须 LLM_MODE=stub，0 花费）")
        parser_.add_argument("--timeout", type=float, default=runner.TIMEOUT_SECONDS)
        parser_.add_argument("--poll", type=float, default=runner.POLL_SECONDS)
        parser_.add_argument("--out", type=Path, help="计划 JSON 写出位置，默认 storage/evalhub/")

    args = parser.parse_args(argv)
    if args.command == "db":
        if args.action == "init":
            result = store.init_db()
            _emit(dict(**result, tables=store.existing_tables()), None,
                  f"建表：新建 {result['created'] or '无'}；检查项约束{result['kinds']}；"
                  f"现有 {len(store.existing_tables())}/6")
            return 0
        if args.action == "drop":
            if not args.yes:
                print("drop 需要 --yes：这会删掉评测历史，不删产品表", file=sys.stderr)
                return 2
            store.drop_db()
            _emit(dict(dropped=True), None, "评测表已删除")
            return 0
        _emit(dict(tables=store.existing_tables()), None, str(store.existing_tables()))
        return 0

    if args.command == "cases":
        if args.action == "recycle":
            counts = legacy.recycle(args.root)
            reg = registry.load()
            _emit(dict(recycled=counts, problems=reg.problems, hashes=reg.file_hashes), args.out,
                   f"回收用例 {counts}；校验问题 {len(reg.problems)} 条")
            return 1 if reg.problems else 0
        reg = registry.load()
        _emit(dict(problems=reg.problems, hashes=reg.file_hashes, cases=len(reg.cases), suites=len(reg.suites),
                   rubrics={rid: item.get("disposition", {}).get("status") for rid, item in reg.rubrics.items()}),
              args.out, "注册表校验通过" if not reg.problems else "注册表有问题：\n" + "\n".join(reg.problems))
        return 1 if reg.problems else 0

    reg = registry.load()
    if reg.problems:
        print("注册表校验未通过：\n" + "\n".join(reg.problems), file=sys.stderr)
        return 1
    suites = None
    if args.command in ("import", "verify"):
        suites = list(legacy.BATCHES) if args.suite == "all" else [args.suite]
        unknown = [s for s in suites if s not in legacy.BATCHES]
        if unknown:
            print(f"未知批次：{unknown}（可选 {sorted(legacy.BATCHES)} 或 all）", file=sys.stderr)
            return 2

    if args.command == "recordings":
        issues, summary = recordings.check_all(reg)
        for text in issues:
            print(f"× {text}", file=sys.stderr)
        _emit(dict(problems=issues, **summary), args.out,
              f"录音 {summary['recordings']} 条 / 往返 {summary['round_trips']} 次"
              f"（重建的被拒尝试 {summary['rejected_attempts']} 次）；"
              f"体检{'通过' if not issues else f'不通过：{len(issues)} 条'}")
        return 1 if issues else 0

    with store.session() as db:
        if args.command == "import":
            if len(store.existing_tables()) < 6:
                print("先跑 `db init` 建表", file=sys.stderr)
                return 2
            results = {suite: legacy.import_batch(suite, db, args.root, reg) for suite in suites}
            _emit(results, None, json.dumps(results, ensure_ascii=False))
            return 0
        if args.command == "verify":
            if args.run and len(suites) != 1:
                print("--run 只配单个 --suite：复算一次只对一包", file=sys.stderr)
                return 2
            candidates = {suite: db.scalars(select(store.EvalRun).where(store.EvalRun.suite == suite)
                                            .order_by(store.EvalRun.started_at)).all() for suite in suites}
            missing = [suite for suite, rows in candidates.items() if not rows]
            if missing:
                print(f"这些批还没导入：{missing}", file=sys.stderr)
                return 2
            if args.run:
                chosen = [row for row in candidates[suites[0]] if row.id == args.run]
                if not chosen:
                    print(f"批次 {args.run} 不在 suite {suites[0]} 里（该 suite 现有 "
                          f"{[f'{row.id[:8]}/{row.status}' for row in candidates[suites[0]]]}）", file=sys.stderr)
                    return 2
            else:
                ambiguous = {suite: rows for suite, rows in candidates.items() if len(rows) > 1}
                if ambiguous:
                    print("复算对账只认导入的归档批，但这些 suite 在库里不止一批"
                          "（预演、回放与今天新跑的批都各算一批）：", file=sys.stderr)
                    for suite, rows in ambiguous.items():
                        print(f"  {suite}: {[f'{row.id[:8]}/{row.status}' for row in rows]}；"
                              f"请用 --suite {suite} --run <批次 id> 点名要复算哪一批", file=sys.stderr)
                    return 2
                chosen = [rows[0] for rows in candidates.values()]
            not_imported = [row for row in chosen if row.status != "imported"]
            if not_imported:
                print("这些批不是导入的归档批，复算没有可比对的归档口径（要今天的数请用 report --run）："
                      + "、".join(f"{row.suite}/{row.id[:8]}={row.status}" for row in not_imported), file=sys.stderr)
                return 2
            runs = {row.suite: row for row in chosen}
            results = {suite: report.verify(suite, db, runs[suite], reg, args.root) for suite in suites}
            for suite, entry in results.items():
                bad = {path: value for path, value in entry["paths"].items()
                       if value["status"] in ("mismatch", "missing_in_recompute", "extra_in_recompute")}
                line = f"{suite}: {'通过' if entry['passed'] else '不通过'} {entry['counts']}"
                for path, value in list(bad.items())[:40]:
                    line += f"\n  {path}: {value['status']} old={value.get('old')!r} new={value.get('new')!r}"
                print(line, flush=True)
            payload = results if args.all_paths else {
                suite: dict(counts=entry["counts"], passed=entry["passed"],
                            bad={p: v for p, v in entry["paths"].items()
                                 if v["status"] in ("mismatch", "missing_in_recompute", "extra_in_recompute")},
                            declared={p: v for p, v in entry["paths"].items()
                                      if v["status"] in ("carried", "not_recomputed")})
                for suite, entry in results.items()}
            _emit(payload, args.out, f"明细写出：{args.out}" if args.out else "")
            return 0 if all(entry["passed"] for entry in results.values()) else 1
        if args.command == "report":
            if not args.run:
                summary = report.hub_summary(db, reg)
                _emit(summary, args.out, json.dumps(summary, ensure_ascii=False, indent=1))
                return 0
            run = _target_run(db, args.run)
            baseline = _target_run(db, args.baseline) if args.baseline else None
            if run is None or (args.baseline and baseline is None):
                missing = args.run if run is None else args.baseline
                print(f"找不到唯一批次：{missing}（同 suite 有多批时请用批次 id）", file=sys.stderr)
                return 2
            try:
                payload = report.run_report(db, reg, run, baseline=baseline)
                markdown = report.render_markdown(payload)
            except report.ReportRefused as exc:
                print(f"报告不成立：{exc}", file=sys.stderr)
                return 2
            json_path, md_path = _report_paths(args.out, run)
            json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            md_path.write_text(markdown, encoding="utf-8")
            head = (f"{run.suite} {run.id}：{run.status}，计入 {payload['denominator']['counted']} 格"
                    f"（排除 {payload['denominator']['excluded'] or '无'}）"
                    f"{'；不进指标' if not payload['in_metrics'] else ''}"
                    f"{'；含 baseline 差值' if baseline else ''}")
            print(f"报告写出：{json_path} 与 {md_path}", flush=True)
            print(head, flush=True)
            if args.format == "md":
                print(markdown, flush=True)
            return 0
        if args.command in ("run", "resume"):
            return _batch(db, reg, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
