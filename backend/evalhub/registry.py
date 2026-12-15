"""用例注册表：git 里的用例文件是唯一写入口，评测表只读它。

三个文件：
- `evals/cases/*.json`  单轮用例（题面 + 期望 + 该用例声明的检查项）。
- `evals/suites.json`   跑批矩阵：用例集 × 变体（档/架构/检查点臂/少样例臂）× 轮次；多轮场景用 `sequences` 保序。
- `evals/rubrics.json`  BC-* badcase 台账的去向：每条要么升成用例，要么显式标 pytest/retired。

`load()` 只做读取与校验，不建表、不连库；校验失败一律返回问题清单，由 CLI 决定退出码。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from evalhub import checks

EVALS_DIR = Path(__file__).resolve().parents[1] / "evals"
CASES_DIR = EVALS_DIR / "cases"
SUITES_FILE = EVALS_DIR / "suites.json"
RUBRICS_FILE = EVALS_DIR / "rubrics.json"

DOMAINS = ("sql", "r", "statistics", "mixed")
EXPECTS = ("check", "refusal", "no_materials", "exercise", "clarify", "message", "hint")
PROVENANCE = ("synthetic", "desensitized")
SPEC_KEYS = ("roles", "no_materials", "no_exercise", "exercise", "example", "clarify", "same_problem", "new_problem",
             "selected", "boundary", "no_fabricated_source", "no_private_leak")
DISPOSITIONS = ("case", "pytest", "retired")
VARIANT_KINDS = ("tier", "architecture", "arm", "few_shot")
# 变体取值的归类；`off` 既是档位又是检查点通道臂，所以只能按 suite 的 variant_kind 判，不能按值猜。
# `on`/`off` 同理既是检查点通道臂（arm）又是少样例臂（few_shot）：两者切换的产品开关完全不同。
TIER_VARIANTS = ("off", "low", "medium", "high")
ARCHITECTURE_VARIANTS = ("single", "multi")
FEW_SHOT_VARIANTS = ("on", "off")
CASE_FIELDS = ("id", "domain", "text", "action", "expects", "spec", "checks", "must_not",
               "provenance", "desensitized_by", "source_badcase")
# 期望 provider 参数只允许登记 provider 日志里真能观测到的键（checks.OBSERVABLE_PARAMS）。
EXPECTED_PARAM_KEYS = ("effort", "thinking", "max_tokens")


@dataclass
class Registry:
    cases: dict[str, dict] = field(default_factory=dict)
    suites: dict[str, dict] = field(default_factory=dict)
    rubrics: dict[str, dict] = field(default_factory=dict)
    file_hashes: dict[str, str] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load(evals_dir: Path | None = None) -> Registry:
    root = evals_dir or EVALS_DIR
    cases_dir = root / "cases"
    reg = Registry()
    for path in sorted(cases_dir.glob("*.json")):
        payload = _read(path)
        reg.file_hashes[f"cases/{path.name}"] = _sha256(path)
        for case in payload.get("cases", []):
            if case["id"] in reg.cases:
                reg.problems.append(f"用例 id 重复：{case['id']}（{path.name}）")
            case["_file"] = f"cases/{path.name}"
            reg.cases[case["id"]] = case
    for name, path in (("suites.json", root / "suites.json"), ("rubrics.json", root / "rubrics.json")):
        if path.exists():
            reg.file_hashes[name] = _sha256(path)
            payload = _read(path)
            if name == "suites.json":
                reg.suites = payload.get("suites", {})
            else:
                reg.rubrics = {item["id"]: item for item in payload.get("items", [])}
        else:
            reg.problems.append(f"缺少 {name}：{path}")
    reg.problems.extend(validate(reg))
    return reg


def validate(reg: Registry) -> list[str]:
    problems: list[str] = []
    for case_id, case in reg.cases.items():
        for key in CASE_FIELDS:
            if key not in case:
                problems.append(f"{case_id}: 缺字段 {key}")
        if case.get("domain") not in DOMAINS:
            problems.append(f"{case_id}: domain 未知 {case.get('domain')!r}")
        if case.get("expects") not in EXPECTS:
            problems.append(f"{case_id}: expects 未知 {case.get('expects')!r}")
        if case.get("provenance") not in PROVENANCE:
            problems.append(f"{case_id}: provenance 未知 {case.get('provenance')!r}")
        if case.get("provenance") == "desensitized" and not case.get("desensitized_by"):
            problems.append(f"{case_id}: 脱敏题必须写 desensitized_by")
        if not str(case.get("text", "")).strip():
            problems.append(f"{case_id}: 题面为空")
        declared = case.get("checks", [])
        if not declared:
            problems.append(f"{case_id}: 没声明任何检查项，等于没有门禁")
        for kind in declared:
            if kind not in checks.KNOWN_KINDS:
                problems.append(f"{case_id}: 检查项 {kind} 不在 KNOWN_KINDS")
        for kind in case.get("must_not", []):
            if kind not in checks.KNOWN_KINDS:
                problems.append(f"{case_id}: must_not 项 {kind} 不在 KNOWN_KINDS")
        for key in case.get("spec", {}):
            if key not in SPEC_KEYS:
                problems.append(f"{case_id}: spec 键 {key} 未登记，检查层不会消费它")
        source = case.get("source_badcase")
        if source and reg.rubrics and source not in reg.rubrics:
            problems.append(f"{case_id}: source_badcase {source} 不在 rubrics 台账")
    suite_case_ids: set[str] = set()
    for name, suite in reg.suites.items():
        ids = list(suite.get("cases", []))
        for sequence in suite.get("sequences", {}).values():
            ids.extend(sequence)
        if not ids:
            problems.append(f"suite {name}: 没有用例")
        for case_id in ids:
            if case_id not in reg.cases:
                problems.append(f"suite {name}: 引用不存在的用例 {case_id}")
            suite_case_ids.add(case_id)
        if suite.get("track_contract_fp"):
            for variant in suite.get("variants", []):
                if not (suite.get("expected_contract_fp") or {}).get(variant):
                    problems.append(f"suite {name}: 声明跟踪契约指纹但变体 {variant} 缺 expected_contract_fp")
        elif suite.get("expected_contract_fp"):
            problems.append(f"suite {name}: track_contract_fp=false 却登记了期望指纹")
        kind = suite.get("variant_kind")
        if kind not in VARIANT_KINDS:
            problems.append(f"suite {name}: variant_kind 必须是 {VARIANT_KINDS}，runner 无法据此设置变体")
        for variant in suite.get("variants", []):
            if kind == "tier" and variant not in TIER_VARIANTS:
                problems.append(f"suite {name}: variant_kind=tier 但变体 {variant} 不是思考档位")
            if kind == "few_shot" and variant not in FEW_SHOT_VARIANTS:
                problems.append(f"suite {name}: variant_kind=few_shot 但变体 {variant} 不是 on/off；"
                                "runner 按值切 teaching_r_few_shot_enabled，多余的值会静默当 off 跑")
        if kind == "few_shot":
            missing = sorted(set(FEW_SHOT_VARIANTS) - set(suite.get("variants", [])))
            if missing:
                problems.append(f"suite {name}: 少样例对照缺臂 {missing}；只登记一臂与自身没有对照，不构成 A/B")
        if kind == "tier":
            params = suite.get("expected_provider_params") or {}
            for variant in suite.get("variants", []):
                entry = params.get(variant)
                if not entry:
                    problems.append(f"suite {name}: 档位 {variant} 缺 expected_provider_params，保真只能记 na")
                    continue
                unknown = sorted(set(entry) - set(EXPECTED_PARAM_KEYS))
                if unknown:
                    problems.append(f"suite {name}: 档位 {variant} 的期望参数 {unknown} 不在 provider 日志可观测键 {list(EXPECTED_PARAM_KEYS)} 内")
    for case_id in reg.cases:
        if case_id not in suite_case_ids:
            problems.append(f"{case_id}: 没有被任何 suite 引用")
    for rid, item in reg.rubrics.items():
        disposition = item.get("disposition") or {}
        status = disposition.get("status")
        if status not in DISPOSITIONS:
            problems.append(f"{rid}: 去向未定（status 必须是 {DISPOSITIONS}）")
            continue
        if not str(disposition.get("note", "")).strip():
            problems.append(f"{rid}: 去向缺理由")
        if status == "case":
            if not disposition.get("case_ids"):
                problems.append(f"{rid}: 标为 case 却没给出 case_ids")
            for case_id in disposition.get("case_ids", []):
                if case_id not in reg.cases:
                    problems.append(f"{rid}: 引用不存在的用例 {case_id}")
        if status == "pytest":
            for path in disposition.get("tests", []):
                if not (EVALS_DIR.parent / path).exists():
                    problems.append(f"{rid}: pytest 去向指向不存在的 {path}")
            if not disposition.get("tests"):
                problems.append(f"{rid}: 标为 pytest 却没给出 tests")
        if status == "retired" and not disposition.get("approved_by"):
            problems.append(f"{rid}: retired 需要写明批准人")
        turn_id = f"{item.get('scenario')}.{item.get('case')}"
        if turn_id not in reg.cases:
            problems.append(f"{rid}: 台账轮次 {turn_id} 没被回收成用例")
    problems.extend(ledger_drift(reg))
    return problems


LEDGER_FILE = "teaching_ab_cases.json"
LEDGER_FIELDS = ("title", "scenario", "case", "input", "expected", "references")


def ledger_drift(reg: Registry, ledger_path: Path | None = None) -> list[str]:
    """`evals/rubrics.json` 必须与 `backend/evals/teaching_ab_cases.json` 的台账逐字段相等。

    两处真源迟早会漂，所以台账文件在这里被当作校验对象而不是复制品：
    rubrics.json 只允许多出 `disposition` 一个键。
    """
    path = ledger_path or EVALS_DIR / LEDGER_FILE
    if not path.exists():
        return [f"台账对照跳过：找不到 {path.name}"]
    if not reg.rubrics:
        return []
    original = {item["id"]: item for item in _read(path).get("rubrics", [])}
    problems: list[str] = []
    for rid in original.keys() - reg.rubrics.keys():
        problems.append(f"{rid}: 台账里有、rubrics.json 里没有（去向缺失）")
    for rid in reg.rubrics.keys() - original.keys():
        problems.append(f"{rid}: rubrics.json 里多出的一条，台账没有")
    for rid, item in reg.rubrics.items():
        source = original.get(rid)
        if not source:
            continue
        for key in LEDGER_FIELDS:
            if item.get(key) != source.get(key):
                problems.append(f"{rid}: 字段 {key} 与台账不一致")
        extra = set(item) - set(source) - {"disposition"}
        if extra:
            problems.append(f"{rid}: rubrics.json 多出未登记的键 {sorted(extra)}")
    return problems


def suite_cells(reg: Registry, suite_name: str) -> list[dict]:
    """展开跑批矩阵：返回 [{case_id, variant, round_number, sequence}]，顺序即执行顺序。"""
    suite = reg.suites[suite_name]
    variants = suite.get("variants", [""])
    rounds = int(suite.get("rounds", 1))
    cells: list[dict] = []
    if suite.get("sequences"):
        for scenario, ids in suite["sequences"].items():
            for variant in variants:
                for round_number in range(1, rounds + 1):
                    for position, case_id in enumerate(ids, start=1):
                        cells.append(dict(case_id=case_id, variant=variant, round_number=round_number,
                                          sequence=scenario, position=position))
        return cells
    for case_id in suite.get("cases", []):
        for variant in variants:
            for round_number in range(1, rounds + 1):
                cells.append(dict(case_id=case_id, variant=variant, round_number=round_number,
                                  sequence=None, position=1))
    return cells


def expected_fp(reg: Registry, suite_name: str, variant: str) -> str | None:
    return (reg.suites.get(suite_name, {}).get("expected_contract_fp") or {}).get(variant)
