"""离线 R 判分：拿冻结在 `evals/r_coding/` 的评分资产，重算一个证据目录里每格的代码对错。

判分为何不进 runner：runner 只发问与留证据，不承担执行候选代码的能力（DECISIONS §17）；
R 对错是跑完之后用同一对 fixture 与同一份 judge 另算一遍，证据目录里只留题面回答与实际注入的示例。

三种用法（都只读，不发任何 provider 请求，只在隔离 Rscript 里执行候选代码）：

    cd backend && .venv/Scripts/python.exe scripts/evalhub_r_judge.py <证据目录>
        逐格判分，写 <证据目录>/judgments.json；--scan 只做静态白名单检查（SAFE/REVIEW/INVALID），不执行。
    ... scripts/evalhub_r_judge.py --self-check
        标定：参考解必须 3/3 PASS，故意写错的解必须至少被一道 fixture 拒掉。
    ... scripts/evalhub_r_judge.py --archive-check <2026-11-18 证据目录>
        旧批 60 个 R 格逐格复判，与归档 judgments.json 的每道 fixture 结果比对；
        这是"judge 改动没有动旧口径"这项声明的来源，不是凭注释说的话。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evalhub import runner  # noqa: E402

ASSETS = Path(__file__).resolve().parents[1] / "evals" / "r_coding"
# fixture 组按批次配对：新批用 6 道原题 + 9 道新题，旧批复判用 6 道原题 + 当年那 9 道 r-new-*。
FIXTURES = {"few_shot": (ASSETS / "fixtures_archived.R", ASSETS / "fixtures_few_shot.R"),
            "archived": (ASSETS / "fixtures_archived.R", ASSETS / "fixtures_archived_r_new.R")}
# 判分用的 R 与库目录是钉死的：换版本等于换评分口径，必须重跑 --self-check 与 --archive-check。
RSCRIPT = os.environ.get("DATAPILOT_RSCRIPT", r"C:\Program Files\R\R-4.5.2\bin\x64\Rscript.exe")
R_LIBS = os.environ.get("DATAPILOT_R_LIBS", os.path.expanduser(r"~\AppData\Local\R\win-library\4.5"))
BLOCKS = re.compile(r"(?ms)^\s*```([^`\n]*)\r?\n(.*?)^\s*```[ \t]*(?=\r?$)")
TESTS = 3


def extract_code(reply: str) -> str:
    """题面要求只给一个代码块：块数不是 1 就没法判，直接算没给代码。"""
    targets = [body.strip() for lang, body in BLOCKS.findall(reply)
               if lang.strip().lower() in ("r", "", "rscript")]
    if len(targets) != 1:
        raise ValueError(f"期望恰好一个 R 代码块，实际 {len(targets)}")
    return targets[0] + "\n"


def judge_file(file: Path, task: str, *, group: str, scan: bool = False) -> tuple[str, str, list[dict]]:
    """在隔离 Rscript 里跑一份候选代码，返回 (判定, 说明, 三道 fixture 的逐条结果)。

    stdout 的每一行都由 judge.R 定义；出现 TEST 行数不等于 3 或包缺失都算评分环境坏了，
    绝不当成"这格没通过"——评分器坏了不能折算成学生的错。
    """
    env = {**os.environ, "R_LIBS": R_LIBS, "DATAPILOT_SCAN_ONLY": "1" if scan else "0"}
    pair = FIXTURES[group]
    process = subprocess.run([RSCRIPT, "--vanilla", str(ASSETS / "judge.R"), str(pair[0]), str(pair[1]),
                              str(file), task], env=env, cwd=str(file.parent),
                             capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    tests: list[dict] = []
    for line in process.stdout.splitlines():
        if line.startswith(("REVIEW\t", "INVALID\t")):
            kind, _, detail = line.partition("\t")
            return kind.lower(), detail, []
        if scan and line.startswith("SAFE"):
            return "safe", "", []
        if line.startswith("TEST\t"):
            _, index, status, detail = line.split("\t", 3)
            tests.append(dict(test=int(index), passed=status == "PASS", detail=detail))
    if process.returncode or len(tests) != TESTS:
        raise RuntimeError(f"{file.name} 评分环境异常\n{process.stdout}\n{process.stderr}")
    if any("there is no package called" in item["detail"] for item in tests):
        raise RuntimeError(f"{file.name} 缺少 R 库，评分环境不完整")
    return ("pass" if all(item["passed"] for item in tests) else "fail"), "", tests


def judge_dir(evidence: Path, *, scan: bool) -> None:
    rows = json.loads((evidence / "results.json").read_text(encoding="utf-8"))
    protocol = json.loads((evidence / "protocol.json").read_text(encoding="utf-8"))
    field = runner.VARIANT_ROW_KEY[protocol["variant_kind"]]
    planned = {(cell["case_id"], cell["round_number"], cell["variant"]) for cell in protocol["cells"]}
    seen = {(row["case"], row["round"], row[field]) for row in rows}
    assert planned == seen, f"证据目录格子与协议不一致，缺 {sorted(planned - seen)[:5]}，多 {sorted(seen - planned)[:5]}"
    assert all(row["domain"] == "r" for row in rows), "本批评的是 R 代码，出现别的域就说明配错了目录"
    code_dir = evidence / "code"
    code_dir.mkdir(exist_ok=True)
    results = []
    for row in sorted(rows, key=lambda item: (item["case"], item["round"], item[field])):
        verdict = dict(case=row["case"], round=row["round"], arm=row[field],
                       contract_fp=row.get("contract_fp"), tests=[])
        if row.get("status") != "completed" or not row.get("turn"):
            verdict.update(verdict="incomplete", detail=row.get("infra_note") or row.get("error_type") or "无 turn")
        else:
            try:
                code = extract_code(row["turn"]["reply"])
            except ValueError as exc:
                verdict.update(verdict="no_code", detail=str(exc))
            else:
                file = code_dir / f"{row['case']}_{row['round']}_{row[field]}.r"
                file.write_bytes(code.encode("utf-8"))
                status, detail, tests = judge_file(file, row["case"], group="few_shot", scan=scan)
                verdict.update(verdict=status, detail=detail, tests=tests)
        results.append(verdict)
        if verdict["verdict"] not in ("pass", "safe"):
            print(verdict["case"], verdict["round"], verdict["arm"], verdict["verdict"],
                  verdict["detail"] or [item for item in verdict["tests"] if not item["passed"]][:1], flush=True)
    print(Counter(item["verdict"] for item in results), flush=True)
    if not scan:
        assert all(item["verdict"] != "review" for item in results), \
            "有候选代码用到白名单外的符号，判分器不能猜它安全；先复核符号再重跑"
        (evidence / "judgments.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n",
                                                 encoding="utf-8")


def self_check() -> None:
    """标定评分资产：参考解满分，故意写错的解必须被抓住，否则 fixture 只是装饰。"""
    tasks = sorted(path.stem for path in (ASSETS / "solutions" / "reference").glob("*.R"))
    wrong_dir = ASSETS / "solutions" / "wrong"
    assert tasks == sorted(path.stem for path in wrong_dir.glob("*.R")), "参考解与错解不成对"
    for task in tasks:
        status, detail, tests = judge_file(ASSETS / "solutions" / "reference" / f"{task}.R", task, group="few_shot")
        assert status == "pass", f"{task} 参考解没过：{status} {detail or tests}"
        assert len(tests) == TESTS and all(item["passed"] for item in tests), task
        status, detail, tests = judge_file(wrong_dir / f"{task}.R", task, group="few_shot")
        assert status == "fail", f"{task} 的错解没被任何 fixture 拒掉，这道题没有鉴别力"
        missed = sum(1 for item in tests if item["passed"])
        print(f"{task}: reference {TESTS}/{TESTS}, wrong {missed}/{TESTS}", flush=True)


def archive_check(evidence: Path) -> None:
    """旧批每道 fixture 的逐条结果都要复判一致，含当年 pass 与 fail 的两面。"""
    archived = json.loads((evidence / "judgments.json").read_text(encoding="utf-8"))
    checked, drifted = 0, []
    for row in archived:
        if not row["case"].startswith("r-") or row["verdict"] not in ("pass", "fail"):
            continue
        file = evidence / "code" / f"{row['case']}_{row['round']}_{row['arm']}.r"
        status, _detail, tests = judge_file(file, row["case"], group="archived")
        want = [item["passed"] for item in row["tests"]]
        got = [item["passed"] for item in tests]
        checked += 1
        if status != row["verdict"] or want != got:
            drifted.append(dict(case=row["case"], round=row["round"], arm=row["arm"],
                                archived=row["verdict"], now=status, want=want, got=got))
    print(f"archive R cells rejudged={checked} drifted={len(drifted)}", flush=True)
    for item in drifted[:10]:
        print(json.dumps(item, ensure_ascii=False), flush=True)
    assert not drifted, "judge 或 fixture 改动复现不出旧批逐格结果，新旧口径已不可比"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("evidence", nargs="?", type=Path, help="评测证据目录（含 results.json 与 protocol.json）")
    parser.add_argument("--scan", action="store_true", help="只做静态白名单检查，不执行候选代码")
    parser.add_argument("--self-check", action="store_true", help="标定参考解与错解")
    parser.add_argument("--archive-check", type=Path, help="复判一个旧批证据目录")
    args = parser.parse_args()
    if args.self_check:
        self_check()
        return
    if args.archive_check:
        archive_check(args.archive_check)
        return
    if not args.evidence:
        parser.error("要判分就给出证据目录，或改用 --self-check / --archive-check")
    judge_dir(args.evidence, scan=args.scan)


if __name__ == "__main__":
    main()
