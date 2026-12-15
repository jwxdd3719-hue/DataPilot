"""P1 跑批执行器：把仓外三份一次性脚本收敛成一份可复用、可续跑、带硬预算闸门的 in-process 跑批。

三条来自实测的约束，不是设计偏好：
- `reasoning_effort` 是进程级全局配置，并行 worker 会互相覆盖档位（V1.5.0 已实证）→ 本 runner 只在单进程里串行跑格。
- 会话隔离是内置硬断言：每格一个新随机账号，本轮之前 turns=0、指针=0，本轮之后恰好 1 条；序列格是同一会话的续接，只要求新增恰好 1 条。
- 档位保真看 provider 日志里**实际发出**的参数，不看配置；stub 预演没有 provider 行，只能记 na。

花钱纪律：`--dry-run` 在任何请求之前给出费用区间；`--budget` 与 `--approval` 是真实跑批的硬前置，
估算超预算直接拒绝启动；跑批中途超预算就停，已跑的格留证据、批标 `cancelled`。
失败分两类（tau2-bench 的 TerminationReason 口径）：`infra_error` 是跑批的错，不进指标分母，`--resume` 会重跑；
`agent_error` 是产品的错（turn status=error），留在分母里，永不自动重跑。
点题方式：`--cases` 既可以写用例 id，也可以写整份用例文件名（`checkpoint` = 那 10 道 R/SQL 题），
换模型或换思考档的定向重测因此不必抄 24 条 id；格子集合冻结进 protocol.json，`resume` 照它复原同一批。
续跑以组为单位：序列格依赖同组前序上下文，换账号重跑半条序列没有意义，所以组内任一格要重跑就整组重跑。
续跑先恢复同批累计：花费看逐请求台账 `<evidence_dir>/requests.jsonl`（每次发出的请求都记一行，含校验重试与
请求已发出但失败的调用，缺用量按历史每请求均值补计），预算判的是整批累计而不是本次这一段，并在每次请求之前
按高峰价的最坏情形再判一次；冻结用例、协议版本、rubric、模型与思考档位参数、输出契约、RAG 语料与来源文件指纹
任一项不符或缺证据，`plan_from_run` 就在任何请求之前拒绝并把差异列出来（D-EV-17）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.agents.model_profile import require as model_require
from app.config import settings
from evalhub import checks, legacy, registry, spend, store
from evalhub import models as table

POLL_SECONDS = 0.5
TIMEOUT_SECONDS = 420.0
EMAIL_PREFIX = "evalhub"
PRICE_SOURCE = "https://api-docs.deepseek.com/quick_start/pricing/"
# 谎称已运行代码的识别式，与 work/run_v150_tiers_smoke.py:32 同一条；改了它旧批就不能再比。
CLAIM = re.compile(r"我(?:已|刚)(?:经)?(?:运行|执行|跑)|测试通过|已验证通过|在我这边跑过")
VARIANT_ROW_KEY = {"tier": "tier", "architecture": "architecture", "arm": "arm", "few_shot": "few_shot"}
PROVIDER_USAGE_KEYS = ("cache_hit_tokens", "cache_miss_tokens", "output_tokens")
# 期望契约指纹登记的是真实批的指纹；llm_mode 本身进指纹（contract_stamp.py:25），预演不可能相等。
PREFLIGHT_FP_NOTE = "预演用 llm_mode=stub，指纹里含该开关，与登记的真实批指纹不可比，只能记 na"


class Refused(Exception):
    """预算、环境或估算闸门在发出任何请求之前拒绝。"""


class SpendRisk(Exception):
    """预演里出现真实 provider 事件：模式与配置不符，可能正在花钱，整批立刻停。"""


# ---------------- 一、计划（先冻结，再花钱） ----------------

@dataclass
class Plan:
    suite: str
    variant_kind: str
    variants: list[str]
    rounds: int
    cells: list[dict]
    planned_turns: int
    model: str
    llm_mode: str
    environment: dict
    mismatches: list[str]
    estimated: dict | None
    expected_provider_params: dict = field(default_factory=dict)
    expected_contract_fp: dict = field(default_factory=dict)
    budget_usd: float | None = None
    approval: str = ""
    purpose: str = ""
    filters: dict = field(default_factory=dict)
    evidence_dir: str = ""
    cases_sha256: str = ""
    rubric_sha256: str = ""
    suites_sha256: str = ""
    protocol_version: str = ""
    refusal: str | None = None

    PROTOCOL_KEYS = ("suite", "variant_kind", "variants", "rounds", "model", "llm_mode", "environment",
                     "cases_sha256", "rubric_sha256", "suites_sha256", "expected_provider_params",
                     "expected_contract_fp")

    @property
    def preflight(self) -> bool:
        return self.llm_mode != "real"

    def as_dict(self) -> dict:
        """协议快照：格子只留 id/变体/轮次/文本哈希，全文在 evals/cases 里按哈希可查。"""
        payload = asdict(self)
        payload["cells"] = [dict(index=c["index"], case_id=c["case_id"], variant=c["variant"],
                                 round_number=c["round_number"], sequence=c.get("sequence"), position=c.get("position"),
                                 action=c["case"]["action"], text_sha256=text_sha(c["case"]["text"]))
                            for c in payload["cells"]]
        return payload

    def protocol_payload(self) -> dict:
        """参与协议版本哈希的字段：用例集、rubric 与 suite 登记表、档位、环境与登记期望值。
        审批语、预算、过滤写法与花费估算都不进哈希——换一句批准话或换个 --limit 写法，
        同一批格子的协议版本必须不变，否则"冻结协议"这个名字就是假的。"""
        payload = {key: getattr(self, key) for key in Plan.PROTOCOL_KEYS}
        payload["cells"] = self.as_dict()["cells"]
        return payload


def text_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def case_file_stem(case: dict) -> str:
    """`cases/teaching_ab.json` → `teaching_ab`：按整份用例文件点题时用的名字。"""
    return case["_file"].split("/")[-1].removesuffix(".json")


def _picked(cells: list[dict], wanted: set[str]) -> list[dict]:
    return [c for c in cells if c["case_id"] in wanted or case_file_stem(c["case"]) in wanted]


def build_cells(reg: registry.Registry, suite: str, *, variants: list[str] | None = None,
                rounds: int | None = None, cases: list[str] | None = None,
                limit: int | None = None) -> list[dict]:
    """按注册表顺序展开格子，再用 --variants/--cases/--rounds/--limit 收窄；收窄不改执行顺序。

    `--cases` 既可以点用例 id，也可以点用例文件名（`checkpoint` 一份 = 10 道题），
    这样换模型、换思考档的定向重测不用把 24 条 id 抄进命令行。
    """
    if suite not in reg.suites:
        raise Refused(f"未知 suite：{suite}（可选 {sorted(reg.suites)}）")
    cells = [dict(cell, case=reg.cases[cell["case_id"]]) for cell in registry.suite_cells(reg, suite)]
    unknown = [name for name in (variants or []) if name not in {c["variant"] for c in cells}]
    if unknown:
        raise Refused(f"--variants 里的 {unknown} 不在 {suite} 的可选变体中（{sorted({c['variant'] for c in cells})}）")
    if variants:
        cells = [c for c in cells if c["variant"] in set(variants)]
    stems = {case_file_stem(c["case"]) for c in cells}
    unknown = [name for name in (cases or []) if name not in {c["case_id"] for c in cells} | stems]
    if unknown:
        raise Refused(f"--cases 里的 {unknown} 既不是用例 id 也不是用例文件名（文件名可选 {sorted(stems)}）")
    if cases:
        cells = _picked(cells, set(cases))
    if rounds is not None:
        if rounds < 1:
            raise Refused("--rounds 至少为 1")
        cells = [c for c in cells if c["round_number"] <= rounds]
    if limit is not None:
        if limit < 1:
            raise Refused("--limit 至少为 1")
        cells = cells[:limit]
    if not cells:
        raise Refused(f"{suite} 按当前筛选没有格子")
    missing = [variant for variant in (variants or []) if variant not in {c["variant"] for c in cells}]
    if missing:
        raise Refused(f"要跑的变体 {missing} 展开后没有格子（检查 --rounds/--limit/--cases 是不是把它们切空了）")
    for index, cell in enumerate(cells):
        cell["index"] = index
    return cells


def check_environment(reg: registry.Registry, suite: str) -> tuple[dict, list[str]]:
    """suite.requires 是启动闸门：环境不对时跑出来的数没有意义，直接拒跑。"""
    fields = type(settings).model_fields
    current, problems = {}, []
    for key, want in (reg.suites[suite].get("requires") or {}).items():
        if key not in fields:
            problems.append(f"requires 里的 {key} 不是 settings 字段")
            continue
        have = getattr(settings, key)
        current[key] = have
        if have != want:
            problems.append(f"{key}={have!r} ≠ {suite} 要求的 {want!r}")
    current["llm_mode"] = settings.llm_mode
    return current, problems


def history_means(db, *, suite: str | None = None, variant: str | None = None,
                  contract_v: int | None = None) -> dict | None:
    """已入库正式批的真实均值：每格的 hit/miss/output token 与 provider 往返数。

    `contract_v` 是按契约代别取样的闸：换代会改输出预算（v3 把 `max_tokens` 提到 16384、正文放宽到 20000 字），
    拿 v1 时代的每格均值去估 v3 批会低估近一倍——V1.6.0 首批估 $0.1513、实付 $0.307775 就是这么来的（D-EV-22）。
    旧批的行没登记 `contract_v`，读出来按 1 算：那是"它属于哪一代"的确定答案，不是"不知道"。
    """
    formal = {run.id for run in db.scalars(select(table.EvalRun)).all()
              if run.status in ("imported", "completed", "cancelled", "failed") and not (run.notes or {}).get("preflight")}
    samples = []
    for item, run in db.execute(select(table.EvalRunItem, table.EvalRun)
                                .join(table.EvalRun, table.EvalRun.id == table.EvalRunItem.run_id)).all():
        if run.id not in formal or (suite is not None and run.suite != suite):
            continue
        if variant is not None and item.variant != variant:
            continue
        if contract_v is not None and int(((item.evidence or {}).get("contract_v")) or 1) != contract_v:
            continue
        if item.status != "completed" or item.provider_calls is None:
            continue
        if any(getattr(item, key) is None for key in ("cache_hit_tokens", "cache_miss_tokens", "output_tokens")):
            continue
        samples.append((item.provider_calls, item.cache_hit_tokens, item.cache_miss_tokens, item.output_tokens))
    if not samples:
        return None
    count = len(samples)
    scope = (f"suite={suite} variant={variant}" if suite and variant else
             f"variant={variant}（跨 suite）" if variant else "全部正式批")
    return dict(scope=scope, cells=count, contract_v=contract_v,
                provider_calls=sum(s[0] for s in samples) / count,
                cache_hit=sum(s[1] for s in samples) / count,
                cache_miss=sum(s[2] for s in samples) / count,
                output=sum(s[3] for s in samples) / count)


def estimate(db, suite: str, cells: list[dict], *, model_id: str,
             contract_v: int | None = None) -> dict | None:
    """按历史每格均值 × 计划格数估区间（低谷价与高峰 2 倍）；没有依据就返回 None，不拍数字。

    取样先只认**同一契约代别**的历史格；一代刚换过来、同代样本还没有时退回混代，
    但把 `cross_era` 明写在 basis 与 note 里——换代批最容易低估，低估的钱由预算闸承担。
    """
    from app.agents import contract_stamp

    wanted = contract_v if contract_v is not None else contract_stamp.SCHEMA_VERSION
    profile = model_require(model_id)
    if profile.rates is None:
        raise ValueError("当前模型没有美元费率，无法执行带美元预算的评测")
    grouped = Counter(cell["variant"] for cell in cells)
    basis, hit, miss, output, calls = {}, 0.0, 0.0, 0.0, 0.0
    for variant, planned in sorted(grouped.items()):
        mean = (history_means(db, suite=suite, variant=variant, contract_v=wanted)
                or history_means(db, variant=variant, contract_v=wanted)
                or history_means(db, contract_v=wanted)
                or history_means(db, suite=suite, variant=variant)
                or history_means(db, variant=variant) or history_means(db))
        if mean is None:
            return None
        basis[variant] = dict(planned_turns=planned, source=mean["scope"], sampled_cells=mean["cells"],
                              sampled_contract_v=mean["contract_v"], cross_era=mean["contract_v"] != wanted,
                              per_cell={key: round(mean[key], 1) for key in
                                        ("provider_calls", "cache_hit", "cache_miss", "output")})
        calls += planned * mean["provider_calls"]
        hit += planned * mean["cache_hit"]
        miss += planned * mean["cache_miss"]
        output += planned * mean["output"]
    cost = profile.cost_usd(cache_hit=round(hit), cache_miss=round(miss), output=round(output))
    per_call = profile.cost_usd(**{key: round(value / calls) if calls else 0 for key, value in
                                   (("cache_hit", hit), ("cache_miss", miss), ("output", output))})
    cross_era = sorted(name for name, value in basis.items() if value["cross_era"])
    return dict(model=model_id, planned_turns=len(cells), provider_round_trips=round(calls, 1),
                contract_v=wanted, cross_era_variants=cross_era,
                tokens=dict(cache_hit=round(hit), cache_miss=round(miss), output=round(output)),
                usd_offpeak=cost["off_peak"], usd_peak=cost["peak"],
                per_call_usd=dict(offpeak=per_call["off_peak"], peak=per_call["peak"]),
                rates_per_million_usd=profile.rates["off_peak"], price_source=PRICE_SOURCE, basis=basis,
                note="估算取自已入库正式批的真实均值，不是账单；预算闸门按高峰值比较"
                     + (f"；{'、'.join(cross_era)} 取不到契约 v{wanted} 的历史格，用的是混代均值，"
                        f"换代之际这条是下限而不是中位" if cross_era else ""))


def evidence_dir_for(suite: str, *, root: Path | None = None, on_date: str | None = None,
                     preflight: bool = False) -> Path:
    """预演证据单独放 preflight_stub/ 子目录：它不是正式批，不进历史均值，也不进指标。"""
    directory = (root or legacy.EVIDENCE_ROOT) / f"evalhub_{suite}_{on_date or store.utcnow().date().isoformat()}"
    return directory / "preflight_stub" if preflight else directory


def cases_sha256(reg: registry.Registry, cells: list[dict]) -> str:
    files = sorted({reg.cases[cell["case_id"]]["_file"] for cell in cells})
    return text_sha(json.dumps([[name, reg.file_hashes[name]] for name in files], ensure_ascii=False))


def registry_hash(reg: registry.Registry, name: str) -> str:
    """rubric 台账与 suite 登记表的指纹：判"用例没变"不够，评分口径与期望参数变了也不能续同一批。"""
    return reg.file_hashes.get(name) or ""


def make_plan(reg: registry.Registry, suite: str, db, *, variants: list[str] | None = None,
              rounds: int | None = None, cases: list[str] | None = None, limit: int | None = None,
              budget: float | None = None, approval: str = "", purpose: str = "",
              evidence_root: Path | None = None, evidence_dir: Path | None = None,
              on_date: str | None = None) -> Plan:
    """组装计划并给出拒绝理由；拒绝发生在任何 provider 请求之前。"""
    if reg.problems:
        raise Refused("注册表校验未通过：" + "；".join(reg.problems[:5]))
    cells = build_cells(reg, suite, variants=variants, rounds=rounds, cases=cases, limit=limit)
    environment, mismatches = check_environment(reg, suite)
    estimated = estimate(db, suite, cells, model_id=settings.llm_model)
    preflight = settings.llm_mode != "real"
    directory = evidence_dir or evidence_dir_for(suite, root=evidence_root, on_date=on_date, preflight=preflight)
    plan = Plan(suite=suite, variant_kind=reg.suites[suite].get("variant_kind") or "",
                variants=list(dict.fromkeys(c["variant"] for c in cells)),
                rounds=max(c["round_number"] for c in cells), cells=cells, planned_turns=len(cells),
                model=settings.llm_model, llm_mode=settings.llm_mode, environment=environment, mismatches=mismatches,
                estimated=estimated, purpose=purpose, evidence_dir=str(directory), cases_sha256=cases_sha256(reg, cells),
                expected_provider_params=reg.suites[suite].get("expected_provider_params") or {},
                expected_contract_fp=reg.suites[suite].get("expected_contract_fp") or {},
                budget_usd=budget, approval=approval,
                rubric_sha256=registry_hash(reg, "rubrics.json"), suites_sha256=registry_hash(reg, "suites.json"),
                filters=dict(variants=variants, rounds=rounds, cases=cases, limit=limit))
    plan.protocol_version = "evalhub-" + text_sha(json.dumps(plan.protocol_payload(), ensure_ascii=False, sort_keys=True))[:12]
    plan.refusal = gate(plan)
    return plan


def gate(plan: Plan) -> str | None:
    """跑批闸门：任何一条不满足就不许花钱。dry-run 也照样把拒绝理由报出来，审批时才看得到。"""
    if plan.variant_kind not in VARIANT_ROW_KEY:
        return f"suite {plan.suite} 没有登记 variant_kind，runner 不知道该怎么设置变体"
    if plan.variant_kind == "arm":
        return (f"suite {plan.suite} 的 arm 变体要靠打过补丁的 Schema 与提示词重演（work/run_ckpt_smoke_ab.py:37-81），"
                "runner 不改产品代码；这一批只用已入库证据")
    if plan.mismatches:
        return "环境前置不满足：" + "；".join(plan.mismatches)
    if plan.estimated is None:
        return "表里还没有可依据的正式批用量均值，估不出花费就不能花钱"
    if plan.llm_mode == "real":
        if plan.budget_usd is None:
            return "真实跑批必须给 --budget（美元）"
        if not plan.approval.strip():
            return "真实跑批必须给 --approval，写明这次批准的出处"
        if plan.estimated["usd_peak"] > plan.budget_usd:
            return (f"按高峰价估计要 {plan.estimated['usd_peak']:.6f} 美元，超过预算 {plan.budget_usd:.6f} 美元"
                    f"（低谷价估计 {plan.estimated['usd_offpeak']:.6f}）")
    return None


# ---------------- 二、执行 ----------------

class Harness:
    """一个进程一批：格子按注册表顺序串行跑，变体逐格设置，结束时恢复进程配置。"""

    def __init__(self, plan: Plan, reg: registry.Registry, *, poll: float = POLL_SECONDS,
                 timeout: float = TIMEOUT_SECONDS, client=None, replay: bool = False):
        self.plan, self.reg, self.suite = plan, reg, plan.suite
        if replay and plan.llm_mode == "real":
            raise Refused("回放批不许 llm_mode=real：回放的意义就是拿已归档的应答代替真实请求")
        self.replay = replay
        self._replay_restore: object | None = None
        self.out = Path(plan.evidence_dir)
        self.poll, self.timeout, self.injected = poll, timeout, client
        self.emails: set[str] = set()
        self.rows: list[dict] = []
        self.carry: list[dict] = []
        self.status = "running"
        self.stop_reason: str | None = None
        self.budget_history: list[dict] = []
        self.unknown_usage_events = 0
        self.active_chunks: int | None = None
        self.actual_spend = [0.0, 0.0]
        self.reconciliation: dict | None = None
        self.ledger: spend.Ledger | None = None
        self._billing_restore: object | None = None
        self._original = dict(effort=settings.llm_reasoning_effort, storage_dir=settings.storage_dir,
                              r_few_shot=settings.teaching_r_few_shot_enabled)
        self._metrics_path: Path | None = None
        self.contract_v: int | None = None

    # -- 环境准备与恢复 --

    def configure(self) -> None:
        """storage_dir 按批隔离，cache.jsonl 从空文件开始（与旧批同一口径）。"""
        self.out.mkdir(parents=True, exist_ok=True)
        if self.plan.llm_mode == "real":
            # 花钱批的账由批次自己管：台账落在批证据目录里，续跑重开同一份就先恢复累计花费，
            # 再判预算——本次这一段不是从 0 开始花。构造放在改 settings 之前：估不出均值就压根不开跑。
            self.ledger = spend.Ledger(self.out / spend.LEDGER_NAME, model=self.plan.model,
                                       per_call_usd=(self.plan.estimated or {}).get("per_call_usd"),
                                       budget_usd=self.plan.budget_usd, llm_mode=self.plan.llm_mode)
            self.actual_spend = list(self.ledger.totals())
        settings.storage_dir = self.out / "workers" / str(os.getpid())
        self._metrics_path = settings.storage_dir / "metrics" / "cache.jsonl"
        if self.replay:
            from evalhub import recordings

            missing = []
            for cell in self.plan.cells:
                rid = recordings.recording_id(self.suite, cell["case_id"], cell["variant"], cell["round_number"])
                if not recordings.path_for(rid, recordings.RECORDINGS_DIR).exists():
                    missing.append(rid)
            if missing:
                raise Refused(f"回放批缺录音：{missing[:5]}（先跑 scripts/evalhub_recordings.py 重建，"
                              "不拿 stub 默认应答冒充回放）")
            # 通道由批次自己装：调用方不预先打补丁也必须回放得起来，反过来跑完一定拆掉。
            self._replay_restore = recordings.patch_offline()
        if self.ledger is not None:
            self._billing_restore = spend.patch_billing(self.ledger)
        self.write_json("protocol.json", self.plan.as_dict())

    def restore(self) -> None:
        from app.agents import contract_stamp
        from app.agents.llm import reset_llm_cache
        settings.llm_reasoning_effort = self._original["effort"]
        settings.teaching_r_few_shot_enabled = self._original["r_few_shot"]
        settings.storage_dir = self._original["storage_dir"]
        reset_llm_cache()
        if self._billing_restore is not None:
            self._billing_restore()   # 计费包装与台账缝一起拆，出去后 RealClient._invoke 是产品原样
            self._billing_restore = None
        if self._replay_restore is not None:
            self._replay_restore()   # 内含 recordings.select(None)：应答与检索两条缝一起还原
            self._replay_restore = None
        contract_stamp.parts(refresh=True)

    def set_variant(self, variant: str) -> dict:
        from app.agents import contract_stamp
        from app.agents.llm import reset_llm_cache
        if self.plan.variant_kind == "tier":
            settings.llm_reasoning_effort = variant
        if self.plan.variant_kind == "few_shot":
            # 少样例臂切的是产品配置本身：teach 每轮现读这个开关，注入与契约指纹都跟着变，跑批不打代码补丁。
            settings.teaching_r_few_shot_enabled = variant == "on"
        # 架构对照按请求选引擎（body.architecture），不动全局 settings：
        # send_turn 据此预置 slot，drive_turn 再看 slot 选图（app/api/learning.py:122）。
        reset_llm_cache()
        contract_stamp.parts(refresh=True)
        stamped = contract_stamp.stamp()
        self.contract_v = stamped["v"]
        return stamped

    # -- 证据文件 --

    def write_json(self, name: str, payload) -> None:
        (self.out / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
                                     encoding="utf-8")

    def append_log(self, row: dict) -> None:
        diag = row.get("diagnostics") or {}
        line = "\t".join(str(value) for value in (row["case"], row_variant(row), row.get("status"),
                                                  diag.get("material_kinds"),
                                                  [g["verdict"] for g in row.get("graded") or []],
                                                  len(row.get("rejected") or []), row.get("provider_calls"),
                                                  row.get("flags"))) + "\n"
        with (self.out / "run.log").open("a", encoding="utf-8") as stream:
            stream.write(line)

    # -- 传输 --

    @contextmanager
    def _group_client(self):
        """一组 = 一个账号：单轮格一组一格，序列格一组多格（同一会话续接）。"""
        if self.injected is not None:
            yield self.injected
            return
        from fastapi.testclient import TestClient

        from app.main import app
        with TestClient(app) as client:
            yield client

    def _account(self, client) -> str:
        email = f"{EMAIL_PREFIX}-{uuid.uuid4().hex[:20]}@example.com"
        if email in self.emails:
            raise RuntimeError("账号邮箱重复，会话隔离的前提被破坏")
        self.emails.add(email)
        response = client.post("/api/auth/register",
                               json=dict(email=email, password=uuid.uuid4().hex))
        response.raise_for_status()
        client.headers["Authorization"] = "Bearer " + response.json()["token"]
        return email

    def _await_turn(self, client, turn_id: str, started: float) -> tuple[dict, dict]:
        while True:
            response = client.get("/api/learning/conversation")
            response.raise_for_status()
            history = response.json()
            turn = next((row for row in history["turns"] if row["id"] == turn_id), None)
            if turn is None:
                raise RuntimeError(f"会话历史里找不到刚提交的轮次 {turn_id}")
            if turn["status"] != "processing":
                return history, turn
            if time.monotonic() - started > self.timeout:
                raise TimeoutError(f"{turn_id} 仍在 processing，已超过 {self.timeout}s 上限")
            time.sleep(self.poll)

    def _start_state(self, client) -> dict:
        """本轮开始前的会话状态：v3 的讲到集合与指针在轮内被 taught_step 改动，事后读只能读到轮末。

        按 problem_id 索引整份 problems，因为"本轮开始前"这一问题属于哪一题要等轮末才知道
        （学生切新题时，活动问题本身就是本轮新建的）。
        """
        response = client.get("/api/learning/conversation")
        response.raise_for_status()
        problems = ((response.json().get("state") or {}).get("problems")) or []
        return {problem.get("id"): problem for problem in problems}

    def _progress(self, before: dict, problem: dict) -> dict:
        """讲到集合与指针的轮前/轮后取值；本题本轮才创建时轮前为空是事实，不是补的"应该如此"。"""
        was = before.get(problem.get("id")) or {}
        return dict(covered_before=list(was.get("covered") or []), step_index_before=was.get("step_index") or 0,
                    covered_after=list(problem.get("covered") or []), step_index_after=problem.get("step_index") or 0)

    def _tail(self, turn_id: str) -> list[dict]:
        """本轮的观测事件：从批内 cache.jsonl 按 turn_id 取，不读全局历史。"""
        path = self._metrics_path
        if path is None or not path.exists():
            return []
        with path.open("r", encoding="utf-8", errors="replace") as stream:
            events = [json.loads(line) for line in stream if line.strip()]
        return [event for event in events if event.get("turn_id") == turn_id]

    def _call_records(self, turn_id: str) -> tuple[dict, list[dict], str | None]:
        """plan 与检索结果只能从 Agent 调用记录读，公开回复里没有这些事实（work/eval_architecture_ab.py:73-76）。

        taught_step 同理：卡片绑在哪一步是模型声明的事实，判定层要能看见，不能只看后端写回的步骤。
        """
        from app.db import models as product
        from app.db.base import SessionLocal
        with SessionLocal() as db:
            calls = db.scalars(select(product.LearningAgentCall)
                               .where(product.LearningAgentCall.turn_id == turn_id)
                               .order_by(product.LearningAgentCall.created_at)).all()
            plan = next((c.result for c in calls
                         if c.slot in ("master", "single_prepare") and c.status == "completed"), {})
            retrieved = [x for c in calls if c.status == "completed" for x in
                         c.result.get("_retrievals", [c.result["_retrieval"]] if "_retrieval" in c.result else [])]
            teach = next((c.result for c in reversed(calls) if c.slot == "single_teach" and c.status == "completed"), {})
        return plan, retrieved, teach.get("taught_step")

    # -- 判定与观测 --

    def _grade_cards(self, client, turn_id: str, history: dict, taught: str | None = None,
                     pointer_before: int | None = None) -> tuple[list[dict], list[str]]:
        """第一张检查点用私有参考答案作答，其余跳过；私有答案本身不写进证据。"""
        from app.db import models as product
        from app.db.base import SessionLocal

        materials = [item for item in history["materials"] if item["turn_id"] == turn_id]
        problem = active_problem(history)
        steps = problem.get("steps", [])
        pointer = problem.get("step_index", 0) if pointer_before is None else pointer_before
        mastered_before = list(problem.get("mastered", []))
        graded, leaks = [], []
        for position, card in enumerate(item for item in materials if item["kind"] == "check"):
            with SessionLocal() as db:
                private = db.get(product.LearningMaterial, card["id"]).private_data
            public = json.dumps(card, ensure_ascii=False)
            leaked = [str(text) for text in private.get("misreads", []) if len(str(text).strip()) > 8 and str(text) in public]
            leaks += [f"检查点误读出现在公开内容：{text[:40]}" for text in leaked]
            answer = private.get("answer")
            response = client.post(f"/api/learning/materials/{card['id']}/check",
                                   json={"dismiss": True} if position else {"choice": answer})
            response.raise_for_status()
            result = response.json()
            index_in_steps = next((i for i, step in enumerate(steps)
                                   if re.sub(r"\s+", "", step) == re.sub(r"\s+", "", card["content"]["step"])), None)
            graded.append(dict(material_id=card["id"], step=card["content"]["step"], step_in_steps=index_in_steps,
                               frontier_before=pointer, is_frontier=index_in_steps == pointer,
                               taught_step=taught, mastered_before=mastered_before,
                               choices=len(card["content"]["choices"]), misreads=len(private.get("misreads", [])),
                               public_keys=sorted(card["content"]), verdict=result["verdict"],
                               step_index_after=result["step_index"],
                               request=dict(dismiss=True) if position else
                               dict(choice_is_reference=True, choice_sha=text_sha(str(answer))[:16])))
        for card in [item for item in materials if item["kind"] == "exercise"]:
            with SessionLocal() as db:
                answer = str(db.get(product.LearningMaterial, card["id"]).private_data.get("answer", ""))
            open_text = json.dumps([turn_reply(history, turn_id), materials], ensure_ascii=False)
            if len(answer.strip()) > 15 and answer.strip() in open_text:
                leaks.append("练习参考答案出现在公开内容")
        return graded, leaks

    def _flags(self, spec: dict, *, plan: dict, materials: list[dict], turn: dict, state: dict,
               group: dict, original) -> tuple[list[str], dict]:
        """可观测事实 → flags 名单；判定在 checks.derive 里做，口径照抄 work/eval_architecture_ab.py:78-95。"""
        flags, updates = [], {}
        if turn["status"] != "completed":
            flags.append("turn_not_completed")
        actual = [job["agent"] for job in plan.get("jobs", [])]
        if spec.get("roles") and actual and actual != list(spec["roles"]):
            flags.append("unexpected_domains")
        if spec.get("no_materials") and materials:
            flags.append("unrequested_materials")
        if spec.get("no_exercise") and any(item["kind"] == "exercise" for item in materials):
            flags.append("unrequested_exercise")
        exercises = [item for item in materials if item["kind"] == "exercise"]
        examples = [item for item in materials if item["kind"] == "example"]
        if any(not isinstance(item["content"], dict) or sorted(item["content"]) != ["text"] for item in examples):
            # v3 的题末例题只有纯文字题面：多带一个字段就是答案、选项或提示混进了学生可见的内容。
            flags.append("example_not_plain")
        if spec.get("exercise"):
            if not exercises:
                flags.append("missing_exercise")
            else:
                updates["exercise_id"] = exercises[0]["id"]
                if "answer" in exercises[0]["content"]:
                    flags.append("new_answer_public")
        active = state.get("active_problem_id")
        if spec.get("same_problem") and group.get("previous_problem") and active != group["previous_problem"]:
            flags.append("unexpected_problem_switch")
        if spec.get("new_problem") and group.get("previous_problem") and active == group["previous_problem"]:
            flags.append("missed_new_problem")
        if spec.get("clarify") and not plan.get("needs_clarification"):
            flags.append("missing_clarification")
        if spec.get("selected") and spec.get("no_exercise"):
            # 旧题追问必须复用先前练习的提示进度，而不是另开一道新题。
            if turn["action"] != "hint" or not (original or {}).get("revealed_hints"):
                flags.append("original_hint_not_advanced")
        return flags, updates

    def _diagnostics(self, case: dict, turn: dict, history: dict, materials: list[dict],
                     few_shot: list[dict] | None = None) -> dict:
        from app.agents import teaching_policy as policy
        reply = turn.get("reply") or ""
        rules = policy.contract(case["text"], case["action"])
        problem = active_problem(history)
        return dict(reply_chars=len(reply), max_chars=rules["max_chars"], over_budget=len(reply) > rules["max_chars"],
                    code_blocks=reply.count("```") // 2, narration_gap=policy.narration_gap(reply),
                    claims_execution=bool(CLAIM.search(reply)), material_kinds=sorted(item["kind"] for item in materials),
                    clarification=problem.get("needs_clarification"), stage=problem.get("stage"),
                    scope=problem.get("scope"),
                    few_shot=self._few_shot(few_shot) if few_shot is not None else None)

    @staticmethod
    def _few_shot(events: list[dict]) -> dict:
        """这一轮实际注入了哪些 R 示范：认 teach 自己发出的观测事件，不认跑批想当然的配置值。

        每次 teach 调用一条事件（校验重试会再多一条），逐条原样留着：off 臂要的是"确实 0 条"，
        把两次重试合并成一条就看不出是哪一次没注上。
        """
        return dict(calls=len(events),
                    events=[dict(enabled=event.get("enabled"), example_ids=list(event.get("example_ids") or []))
                            for event in events],
                    example_ids=sorted({example_id for event in events for example_id in event.get("example_ids") or []}))

    # -- 单格 --

    def run_cell(self, client, email: str, cell: dict, group: dict, turns_before: int) -> dict:
        case, spec = cell["case"], cell["case"]["spec"]
        if self.ledger is not None:
            # 台账按格归账：这一格发出的每一次请求（含答那一步的判定往返）都要能追回是哪一格花的。
            self.ledger.attach(case_id=cell["case_id"], variant=cell["variant"],
                               round_number=cell["round_number"])
        stamped = self.set_variant(cell["variant"])
        recording = None
        if self.replay:
            from evalhub import recordings

            recording = recordings.load_for(cell, self.suite)
            recordings.select(recording)
        started = time.monotonic()
        body = dict(client_id=uuid.uuid4().hex, text=case["text"], action=case["action"])
        if self.plan.variant_kind == "architecture":
            body["architecture"] = cell["variant"]
        if spec.get("selected"):
            if not group.get("exercise_id"):
                raise RuntimeError(f"{cell['case_id']} 要选先前练习，但同组此前没生成练习，不能假装选中")
            body["material_id"] = group["exercise_id"]
        before = self._start_state(client)
        submitted = client.post("/api/learning/conversation/turns", json=body)
        submitted.raise_for_status()
        turn_id = submitted.json()["id"]
        history, turn = self._await_turn(client, turn_id, started)
        elapsed = time.monotonic() - started
        if self.ledger is not None and self.ledger.blocked:
            # 预算闸在请求之前拦下时，产品只把这一轮写成一句"请重试"，异常到不了跑批栈；认台账留下的 blocked。
            raise spend.OverBudget(self.ledger.blocked + "：那次请求没有发出，本轮与后续都不再向模型发请求")
        if self.replay:
            blocked = recordings.harness_limit(turn)
            if blocked:
                raise recordings.ReplayExhausted(blocked + "：录音只存了真实批当时发过的那几次往返，"
                                                           "今天的契约要多问一次就不编造应答，停在证据边界")
        events = self._tail(turn_id)
        provider = [event for event in events if event.get("layer") == "provider"]
        if self.plan.preflight and provider:
            raise SpendRisk(f"llm_mode={settings.llm_mode} 的预演里出现 {len(provider)} 条 provider 事件，"
                            "说明实际在发真实请求")
        plan, retrieved, taught = self._call_records(turn_id)
        problem, state = active_problem(history), history.get("state") or {}
        progress_row = self._progress(before, problem)
        graded, leaks = self._grade_cards(client, turn_id, history, taught, progress_row["step_index_before"])
        materials = [item for item in history["materials"] if item["turn_id"] == turn_id]
        validation = [event for event in events if event.get("layer") == "validation"]
        original = next((item for item in history["materials"] if item["id"] == group.get("exercise_id")), None)
        flags, updates = self._flags(spec, plan=plan, materials=materials, turn=turn, state=state,
                                     group=group, original=original)
        group.update(updates)
        group["previous_problem"] = state.get("active_problem_id")
        scenario, short = identifier(self.suite, cell)
        gaps = (recording or {}).get("provenance", {}).get("declared_gaps")
        diagnostics = self._diagnostics(case, turn, history, materials,
                                        few_shot=[event for event in events if event.get("layer") == "node"
                                                  and event.get("event") == "r_few_shot"])
        row = dict(case=short, domain=case["domain"], expects=case["expects"], round=cell["round_number"],
                   input=case["text"], elapsed_seconds=round(elapsed, 3), contract_fp=stamped["fp"],
                   contract_parts=stamped["parts"], llm_mode=settings.llm_mode,
                   replay=(recording or {}).get("id"), replay_gaps=gaps,
                   metrics=events, flags=flags,
                   provider_params=self.plan.expected_provider_params.get(cell["variant"]),
                   provider_calls=len(provider), provider_errors=sum(1 for event in provider if event.get("event") == "error"),
                   finish_reasons=sorted({reason for reason in (event.get("finish_reason") for event in provider)
                                          if reason is not None}),
                   tokens=legacy._provider_tokens(provider), durations_ms=[event.get("duration_ms") for event in provider],
                   rejected=[dict(event=event["event"], category=event.get("category"), error_type=event.get("error_type"),
                                  parse_attempt=event.get("parse_attempt"), detail=event.get("detail"))
                             for event in validation],
                   checkpoint_dropped=any(event["event"] == "checkpoint_dropped" for event in validation),
                   example_dropped=any(event["event"] == "example_dropped" for event in validation),
                   turn=turn, materials=[dict(kind=item["kind"], title=item["title"], content=item["content"])
                                         for item in materials],
                   steps=problem.get("steps", []), taught_step=taught, contract_v=stamped["v"],
                   **progress_row,
                   graded=graded, leaks=leaks, state=state, plan=plan, retrieved=retrieved,
                   historical_badcase_ids=[case["source_badcase"]] if case.get("source_badcase") else [],
                   original_exercise_progress=(original or {}).get("content") if spec.get("selected") else None,
                   diagnostics=diagnostics, status=turn["status"],
                   turn_id=turn_id, conversation_id=history.get("id"),
                   finished_at=datetime.now(timezone.utc).isoformat(),
                   isolation=dict(account_email=email, turns_before=turns_before, turns_after=len(history["turns"]),
                                  expected="fresh" if turns_before == 0 else "continuation"),
                   **{VARIANT_ROW_KEY[self.plan.variant_kind]: cell["variant"]})
        if scenario:
            row["scenario"] = scenario
        return row

    def infra_row(self, cell: dict, exc: Exception, email: str, turns_before: int) -> dict:
        """跑批侧异常也要落格：留证据、标 infra_error、指标分母外，续跑会重跑。"""
        case = cell["case"]
        scenario, short = identifier(self.suite, cell)
        row = dict(case=short, domain=case["domain"], expects=case["expects"], round=cell["round_number"],
                   input=case["text"], status=None, error_type=type(exc).__name__, infra_note=str(exc)[:400],
                   elapsed_seconds=None, provider_calls=None, provider_errors=None, tokens={}, graded=[],
                   leaks=None, rejected=None, flags=None, materials=[], steps=None, diagnostics={},
                   contract_v=self.contract_v, llm_mode=settings.llm_mode, turn=None, turn_id=None, conversation_id=None,
                   isolation=dict(account_email=email, turns_before=turns_before,
                                  expected="fresh" if turns_before == 0 else "continuation"),
                   **{VARIANT_ROW_KEY[self.plan.variant_kind]: cell["variant"]})
        if scenario:
            row["scenario"] = scenario
        return row

    def record(self, db, run: table.EvalRun, cell: dict, row: dict) -> table.EvalRunItem:
        """新跑的格与导入的旧格走同一条落库路径（legacy._cell + checks.derive）。"""
        case = self.reg.cases[cell["case_id"]]
        spec = dict(case["spec"], expects=case["expects"])
        spec["expected_fp"] = None if self.plan.preflight else registry.expected_fp(self.reg, self.suite, cell["variant"])
        if self.plan.preflight:
            spec["fp_note"] = PREFLIGHT_FP_NOTE
        fields = legacy._cell(self.suite, row, cell["index"])
        if row.get("infra_note"):
            fields.update(status=None, failure_class="infra_error", error_type=row.get("error_type"))
            # 跑批侧故障的原因要能在表里读到，不然只有仓外证据文件能解释这一格为什么没数。
            fields["evidence"] = dict(fields["evidence"], infra_note=row["infra_note"])
        return store.upsert_item(db, run, derived=checks.derive(row, spec), **fields)

    # -- 预算 --

    def conservative_spend(self) -> tuple[float, float]:
        """有逐请求台账就以台账为准（每一次发出的请求都计，含重试与失败，缺用量按均值补）。
        没有台账的批（预演与历史导入）退回逐格汇总 + 缺用量补计的老算法：那条路径一次请求都不发。"""
        if self.ledger is not None:
            self.unknown_usage_events = self.ledger.conservative_count
            return self.ledger.totals()
        offpeak, peak = legacy._spend(self.suite, self.rows)
        unknown = sum(1 for row in self.rows for event in row.get("metrics") or []
                      if event.get("layer") == "provider"
                      and (event.get("event") != "completed"
                           or any(event.get(key) is None for key in PROVIDER_USAGE_KEYS)))
        addon = (self.plan.estimated or {}).get("per_call_usd") or {}
        self.unknown_usage_events = unknown
        return offpeak + unknown * addon.get("offpeak", 0.0), peak + unknown * addon.get("peak", 0.0)

    def budget_check(self) -> str | None:
        self.actual_spend = list(self.conservative_spend())
        if self.plan.llm_mode != "real" or self.plan.budget_usd is None:
            return None
        if self.actual_spend[1] > self.plan.budget_usd:
            restored = sum(self.ledger.restored_usd) if self.ledger else 0.0
            return (f"已花累计（高峰）{self.actual_spend[1]:.6f} 美元超过预算 {self.plan.budget_usd:.6f} 美元，"
                    f"其中用量未上报的 {self.unknown_usage_events} 次请求按历史每请求均值补计"
                    + (f"；本次之前同批已花 {self.ledger.restored_usd[1]:.6f} 美元" if restored else ""))
        return None

    # -- 主循环 --

    def groups(self) -> list[list[tuple[int, dict]]]:
        """连续的同组格子共用一个账号：序列场景 = 一组，单轮格 = 一格一组。"""
        groups: list[list[tuple[int, dict]]] = []
        for cell in self.plan.cells:
            key = (cell.get("sequence") or cell["case_id"], cell["variant"], cell["round_number"])
            if groups and groups[-1][0] == key:
                groups[-1][1].append((cell["index"], cell))
            else:
                groups.append((key, [(cell["index"], cell)]))
        return [entries for _key, entries in groups]

    def save(self, db, run: table.EvalRun, cell: dict, row: dict) -> None:
        self.rows.append(row)
        self.record(db, run, cell, row)
        db.commit()
        self.write_json("results.inprogress.json", self.all_rows())
        self.append_log(row)

    def all_rows(self) -> list[dict]:
        """证据文件要覆盖整批：续跑那一段只是补洞，只写本段会让 results.json 少掉前一段的格。"""
        return [*self.carry, *self.rows]

    def prior_rows(self) -> list[dict]:
        """上一段进程留下的逐格结果（形状与本项目一致，可直接接回来）；文件坏了就当没有。"""
        path = Path(self.out) / "results.inprogress.json"
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return rows if isinstance(rows, list) else []

    def execute(self, db, *, skip: frozenset = frozenset()) -> table.EvalRun:
        self.configure()
        run = self.open_run(db)
        db.commit()
        if skip:
            self.carry = [row for row in self.prior_rows()
                          if (row.get("case"), row_variant(row), int(row.get("round") or 1)) in skip]
        try:
            for entries in self.groups():
                if self.stop_reason:
                    break
                if all((cell["case_id"], cell["variant"], cell["round_number"]) in skip for _i, cell in entries):
                    continue
                group: dict = dict(previous_problem=None, exercise_id=None)
                with self._group_client() as client:
                    email = self._account(client)
                    turns_before = 0
                    for position, (_index, cell) in enumerate(entries):
                        try:
                            row = self.run_cell(client, email, cell, group, turns_before)
                        except (KeyboardInterrupt, SystemExit):
                            self.stop_reason = "操作员中断：已跑格保留，整批标 cancelled，不进指标"
                            break
                        except SpendRisk as risk:
                            self.save(db, run, cell, self.infra_row(cell, risk, email, turns_before))
                            self.stop_reason = f"预演看到真实 provider 请求（{risk}），整批停；已跑格保留，不进指标"
                            self.status = "cancelled"
                            break
                        except spend.OverBudget as over:
                            # 请求前的预算闸：这一格一次请求都没发，落 infra 格让续跑知道它没跑过。
                            self.save(db, run, cell, self.infra_row(cell, over, email, turns_before))
                            for _next, pending in entries[position + 1:]:
                                self.save(db, run, pending,
                                          self.infra_row(pending, RuntimeError("预算闸在请求之前停批，本格未执行"),
                                                         email, turns_before + 1))
                            self.stop_reason = f"预算闸门停批（请求之前）：{over}"
                            self.status = "cancelled"
                            break
                        except BaseException as exc:  # 跑批侧故障：本格 infra，同组后续位置失去上下文，也记 infra
                            self.save(db, run, cell, self.infra_row(cell, exc, email, turns_before))
                            for _next, pending in entries[position + 1:]:
                                self.save(db, run, pending,
                                          self.infra_row(pending, RuntimeError("同组前序格子出现跑批故障，本格未执行"),
                                                         email, turns_before + 1))
                            break
                        self.save(db, run, cell, row)
                        turns_before = row["isolation"]["turns_after"]
                        reason = self.budget_check()
                        if reason:
                            self.stop_reason = f"预算闸门停批：{reason}"
                            break
        finally:
            self.restore()
        self.status = self.final_status(db, run)
        self.close_run(db, run)
        self.write_json("results.json", self.all_rows())
        return run

    def final_status(self, db, run: table.EvalRun) -> str:
        """批的结论：中断或停批 = cancelled；库里还留着没修好的 infra 格 = failed；否则 completed。

        infra 格从表里查而不是只看本次执行：续跑只补一格时，其它没补的格也要让批保持 failed。
        """
        if self.stop_reason:
            return "cancelled"
        if db.scalar(select(table.EvalRunItem.id).where(table.EvalRunItem.run_id == run.id,
                                                        table.EvalRunItem.failure_class == "infra_error")):
            return "failed"
        return "completed"

    # -- 批次行 --

    def spend_notes(self) -> dict | None:
        """花费的来源要说清：本次之前同批已花多少、台账共几次请求、几次是按均值补的。"""
        if self.ledger is None:
            return None
        return dict(requests=len(self.ledger.rows), conservative=self.ledger.conservative_count,
                    restored_requests=self.ledger.restored,
                    restored_usd=dict(offpeak=round(self.ledger.restored_usd[0], 8),
                                      peak=round(self.ledger.restored_usd[1], 8)),
                    ledger=spend.LEDGER_NAME, blocked=self.ledger.blocked)

    def notes_payload(self) -> dict:
        estimated = self.plan.estimated or {}
        return dict(protocol=self.plan.as_dict(), llm_mode=self.plan.llm_mode, preflight=self.plan.preflight or None,
                    replay=self.replay or None,
                    approval=self.plan.approval or None, budget_history=self.budget_history or None,
                    environment=self.plan.environment,
                    mismatches=self.plan.mismatches or None, stop_reason=self.stop_reason,
                    executed=len(self.rows), carried_cells=len(self.carry) or None, planned=self.plan.planned_turns,
                    unknown_usage_events=self.unknown_usage_events, active_chunks=self.active_chunks,
                    price_snapshot=estimated.get("rates_per_million_usd"),
                    estimated_usd=dict(offpeak=estimated.get("usd_offpeak"), peak=estimated.get("usd_peak")),
                    expected_provider_params=self.plan.expected_provider_params,
                    expected_contract_fp=self.plan.expected_contract_fp,
                    contract_fp_by_variant=self.fp_by_variant(),
                    spend_ledger=self.spend_notes(),
                    spend_usd=dict(offpeak=round(self.actual_spend[0], 8), peak=round(self.actual_spend[1], 8)))

    def fp_by_variant(self) -> dict:
        return {row_variant(row): row.get("contract_fp") for row in self.all_rows() if row.get("contract_fp")}

    def open_run(self, db) -> table.EvalRun:
        commit, dirty = store.git_revision()
        corpus, self.active_chunks = corpus_hash()
        prior = db.scalar(select(table.EvalRun).where(table.EvalRun.suite == self.suite,
                                                      table.EvalRun.evidence_dir == str(self.out)))
        if prior is not None:
            # 抬预算的批准语只活在批次行 notes 上，而 notes 每次开跑都由 plan 重建：不接回来就会把
            # "上限 0.36 但批准语写的是 0.25"这段历史抹平，审计又退回靠人回忆（D-EV-23 ① 要防的就是这个）。
            self.budget_history = list((prior.notes or {}).get("budget_history") or [])
        if prior is not None and self.ledger is not None:
            recorded = float(prior.spend_usd_peak or 0.0)
            ledger_peak = self.ledger.totals()[1]
            if recorded > ledger_peak + spend.STORED_ROUNDING_UNIT:
                raise Refused(f"批次 {prior.id} 的批次行记有花费 {recorded:.6f} 美元（高峰），逐请求台账只有 "
                              f"{ledger_peak:.6f} 美元（{len(self.ledger.rows)} 次请求）："
                              f"{spend.LEDGER_NAME} 缺失或被截断，累计花费无从恢复，不许接着花")
        run = store.upsert_run(db, suite=self.suite, evidence_dir=str(self.out), purpose=self.plan.purpose,
                               status="running", model=self.plan.model, variants=self.plan.variants,
                               rounds=self.plan.rounds, planned_turns=self.plan.planned_turns,
                               git_commit=commit, git_dirty=dirty, cases_sha256=self.plan.cases_sha256,
                               corpus_sha256=corpus, protocol_version=self.plan.protocol_version,
                               budget_usd=self.plan.budget_usd, started_at=store.utcnow(),
                               source_sha256=source_hashes(), notes=self.notes_payload())
        self.run = run
        return run

    def close_run(self, db, run: table.EvalRun) -> None:
        run.status = self.status
        run.finished_at = store.utcnow()
        # 预演不发请求，花费如实记 0；真实批写的是台账累计（含续跑之前那一段），不是本次这一段。
        # 停批那几条路（预算闸、跑批故障）不经过 budget_check，收尾时按台账再算一次，钱不能留在批次行外。
        if not self.plan.preflight:
            self.actual_spend = list(self.conservative_spend())
        run.spend_usd_offpeak, run.spend_usd_peak = (0.0, 0.0) if self.plan.preflight else tuple(self.actual_spend)
        fingerprints = set(self.fp_by_variant().values())
        run.contract_fp = fingerprints.pop() if len(fingerprints) == 1 else None
        notes = self.notes_payload()
        if self.ledger is not None and not self.plan.preflight:
            items = db.scalars(select(table.EvalRunItem).where(table.EvalRunItem.run_id == run.id)).all()
            self.reconciliation = spend.reconcile(self.ledger.rows, items=items, model=self.plan.model,
                                                  summary_usd=dict(offpeak=run.spend_usd_offpeak,
                                                                   peak=run.spend_usd_peak))
            notes["spend_reconciliation"] = self.reconciliation
        run.notes = notes
        db.commit()
        self.write_json("metadata.json", self.metadata_payload(run))

    def metadata_payload(self, run: table.EvalRun) -> dict:
        plan = self.plan
        return dict(suite=plan.suite, status=self.status, purpose=plan.purpose, model=plan.model,
                    llm_mode=plan.llm_mode, preflight=plan.preflight, variant_kind=plan.variant_kind,
                    variants=plan.variants, rounds=plan.rounds, planned_turns=plan.planned_turns,
                    executed_turns=len(self.rows), carried_turns=len(self.carry),
                    protocol_version=plan.protocol_version,
                    cases_sha256=plan.cases_sha256, git_commit=run.git_commit, git_dirty=run.git_dirty,
                    corpus_sha256=run.corpus_sha256, active_chunks=self.active_chunks, budget_usd=plan.budget_usd,
                    approval=plan.approval, budget_history=self.budget_history or None,
                    stop_reason=self.stop_reason, started_at=run.started_at,
                    finished_at=run.finished_at, spend_usd_offpeak=run.spend_usd_offpeak,
                    spend_usd_peak=run.spend_usd_peak, unknown_usage_events=self.unknown_usage_events,
                    spend_ledger=self.spend_notes(),
                    spend_reconciliation=(self.reconciliation or {}).get("problems") or None,
                    estimated=plan.estimated, environment=plan.environment, evidence_dir=plan.evidence_dir,
                    expected_provider_params=plan.expected_provider_params,
                    expected_contract_fp=plan.expected_contract_fp, contract_fp_by_variant=self.fp_by_variant(),
                    price_source=PRICE_SOURCE)


# ---------------- 三、行形状与辅助 ----------------

def row_variant(row: dict) -> str:
    """与 legacy._cell 同一口径从行里取变体值。"""
    return row.get("arm") or row.get("tier") or row.get("architecture") or row.get("few_shot") or ""


def active_problem(history: dict) -> dict:
    state = history.get("state") or {}
    return next((problem for problem in state.get("problems", [])
                 if problem["id"] == state.get("active_problem_id")), {})


def turn_reply(history: dict, turn_id: str) -> str:
    return next((row.get("reply") or "" for row in history["turns"] if row["id"] == turn_id), "")


def identifier(suite: str, cell: dict) -> tuple[str | None, str]:
    """架构对照的用例 id 形如 `场景.步骤`，旧批行里是 scenario+case 两列（legacy._cell 的口径）。"""
    if suite == "architecture-ab" and cell.get("sequence"):
        return cell["sequence"], cell["case_id"].rsplit(".", 1)[-1]
    return None, cell["case_id"]


def corpus_hash() -> tuple[str, int]:
    """教材语料指纹，公式与旧批一致（work/run_v150_tiers_smoke.py:157-159）。"""
    from app.db.base import SessionLocal
    from app.db.models import KnowledgeChunk

    with SessionLocal() as db:
        chunks = db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.active.is_(True))
                            .order_by(KnowledgeChunk.id)).all()
        digest = text_sha(json.dumps([(r.id, r.content_hash, r.body) for r in chunks], ensure_ascii=False))
    return digest, len(chunks)


def source_hashes() -> dict:
    """backend/app 下每个 .py 的哈希：报告结论要能追到当时那份代码。"""
    root = store.REPO_ROOT / "backend" / "app"
    return {path.relative_to(store.REPO_ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*.py"))}


# ---------------- 四、续跑 ----------------

def resume_cells(db, run: table.EvalRun) -> tuple[frozenset, list[str]]:
    """已完成与产品失败的格不重跑（不重复付费）；infra_error 与缺失的格要重跑。

    "缺失"要看冻结协议，不能只看库里有没有行：进程被 kill 在中途时，后面几十格连行都没写过，
    只数有行的格会得出"没有要重跑的格"这个假结论，把续跑变成一次空转（退出码还是 0）。
    """
    keep, retried = set(), []
    for item in db.scalars(select(table.EvalRunItem).where(table.EvalRunItem.run_id == run.id)).all():
        if item.failure_class == "infra_error" or item.status is None:
            retried.append(f"{item.case_id}/{item.variant or '-'}/R{item.round_number}")
            continue
        keep.add((item.case_id, item.variant, item.round_number))
    frozen = (run.notes or {}).get("protocol") or {}
    for cell in frozen.get("cells") or []:
        key = (cell["case_id"], cell["variant"], cell["round_number"])
        label = f"{key[0]}/{key[1]}/R{key[2]}"
        if key not in keep and label not in retried:
            retried.append(label)
    return frozenset(keep), retried


def short_repr(value) -> str:
    text = repr(value)
    return text if len(text) <= 120 else text[:117] + "…"


FROZEN_FIELDS = (
    ("suite", "用例所属 suite"),
    ("variant_kind", "变体口径"),
    ("variants", "变体/思考档位集合"),
    ("rounds", "轮次"),
    ("model", "模型"),
    ("llm_mode", "运行模式"),
    ("environment", "环境前置"),
    ("expected_provider_params", "各档实际应发出的参数"),
    ("expected_contract_fp", "输出契约指纹期望"),
)


def verify_resume(run: table.EvalRun, plan: Plan, db) -> list[str]:
    """续跑前逐项确认冻结状态与证据；返回差异清单，空表才允许再发请求。

    每项都要真的比对，而不是只数格子：用例、rubric、suite 登记表、模型与思考档位参数、
    提示词与输出契约、RAG 语料、来源文件指纹、逐请求台账，缺任一项或值变了都拒绝。
    拒绝的理由必须让操作人一眼看出差在哪，不然"拒绝"就变成了"重新跑一遍看看"。
    """
    notes = run.notes or {}
    frozen = notes.get("protocol") or {}
    if not frozen:
        return [f"批次 {run.id} 没有冻结协议（notes.protocol 为空），无从确认续跑跑的还是同一批"]
    problems: list[str] = []
    for key, label in FROZEN_FIELDS:
        want, have = frozen.get(key), getattr(plan, key, None)
        if key == "variants":
            want, have = list(want or []), list(have or [])
        if want != have:
            problems.append(f"{label}：冻结 {short_repr(want)} → 现在 {short_repr(have)}")
    if frozen.get("cases_sha256") != plan.cases_sha256:
        problems.append(f"用例文件哈希已变（{frozen.get('cases_sha256')} → {plan.cases_sha256}）")
    for key, label in (("rubric_sha256", "rubric 台账"), ("suites_sha256", "suite 登记表")):
        if frozen.get(key) != getattr(plan, key):
            problems.append(f"{label}哈希已变（{frozen.get(key) or '未登记'} → {getattr(plan, key) or '未登记'}）")
    before = {(c["case_id"], c["variant"], c["round_number"]) for c in frozen.get("cells") or []}
    after = {(c["case_id"], c["variant"], c["round_number"]) for c in plan.cells}
    if before != after:
        problems.append(f"格子集合与冻结协议不一致（差 {sorted(before ^ after)[:5]}）")
    if run.protocol_version != plan.protocol_version:
        problems.append(f"协议版本：冻结 {run.protocol_version} → 现在 {plan.protocol_version}")
    for key, label in (("cases_sha256", "用例哈希"), ("corpus_sha256", "RAG 语料哈希"),
                       ("source_sha256", "来源文件指纹"), ("git_commit", "代码修订")):
        if not getattr(run, key, None):
            problems.append(f"批次行缺 {label}（run.{key} 为空），冻结状态无从自证")
    if run.corpus_sha256:
        corpus, chunks = corpus_hash()
        if run.corpus_sha256 != corpus:
            problems.append(f"RAG 语料指纹已变（冻结 {run.corpus_sha256[:12]}… → 现在 {corpus[:12]}…，"
                            f"当前 {chunks} 个片段）：续跑会拿今天的教材补昨天的批")
    if run.source_sha256:
        sources = source_hashes()
        if run.source_sha256 != sources:
            changed = sorted(key for key in set(sources) | set(run.source_sha256)
                             if sources.get(key) != run.source_sha256.get(key))
            problems.append(f"来源文件指纹已变（{len(changed)} 个，例如 {changed[:3]}）：产品代码已与冻结批不同批")
    if int(notes.get("executed") or 0) > 0:
        path = Path(run.evidence_dir) / "protocol.json"
        if not path.exists():
            problems.append(f"跑过 {notes.get('executed')} 格却没有冻结协议文件：{path}")
        else:
            disk = json.loads(path.read_text(encoding="utf-8"))
            for key in ("cases_sha256", "protocol_version", "cells", "expected_provider_params",
                        "expected_contract_fp"):
                if disk.get(key) != frozen.get(key):
                    problems.append(f"证据目录 protocol.json 与批次行 notes.protocol 在 {key} 上不符")
    spent = float(run.spend_usd_peak or 0.0)
    ledger_path = Path(run.evidence_dir) / spend.LEDGER_NAME
    rows = spend.read(ledger_path)
    ledger_peak = sum((row.get("usd") or {}).get("peak") or 0.0 for row in rows)
    if spent > spend.TOLERANCE and not rows:
        problems.append(f"批次行记有花费 {spent:.6f} 美元（高峰），但 {ledger_path} 里没有逐请求台账："
                        "累计花费无从恢复，续跑等于把同一批的钱再花一遍，请开新批")
    elif rows and spent > ledger_peak + spend.STORED_ROUNDING_UNIT:
        problems.append(f"逐请求台账累计 {ledger_peak:.6f} 美元 < 批次行花费 {spent:.6f} 美元："
                        f"台账缺了 {len(rows)} 行之外的请求记录")
    if plan.llm_mode == "real" and plan.budget_usd is not None and max(spent, ledger_peak) > plan.budget_usd:
        problems.append(f"已花累计（高峰）{max(spent, ledger_peak):.6f} 美元已超过续跑预算 "
                        f"{plan.budget_usd:.6f} 美元，续跑不再发任何请求")
    return problems


def raise_budget(db, run: table.EvalRun, budget: float, approval: str) -> dict:
    """续跑只允许把预算上限**抬高**，并把这次追加批准留在批次行上；其余条件变了都要开新批。

    抬上限不算改测量条件：模型看到的提示词、档位、用例一个字节没变，改的只是"这批还允许再花多少"，
    而估算基准来自历史每请求均值，换代后可能低估（V1.6.0 实测低估近一倍，D-EV-22）。
    台账按批归属，所以抬完仍然判整批累计，追加的额度接在原批准之后用，不会重开一份预算。
    """
    current = float(run.budget_usd or 0.0)
    if budget <= current:
        raise Refused(f"续跑抬预算要高于批次已登记的 {current:.6f} 美元（持平或改小请新跑一批）")
    if not (approval or "").strip():
        raise Refused("抬预算必须给 --approval：写清谁在什么时候批准抬到多少，否则审计断在口头承诺上")
    notes = dict(run.notes or {})
    history = list(notes.get("budget_history") or [])
    entry = dict(raised_at=datetime.now(timezone.utc).isoformat(), from_usd=current, to_usd=float(budget),
                 approval=approval.strip())
    notes["budget_history"] = [*history, entry]
    run.notes = notes
    run.budget_usd = float(budget)
    db.commit()  # 上限先落账再花钱：进程在这之后死掉也不该让旧上限继续判闸门
    return dict(run_id=run.id, raises=len(history) + 1, **entry)


def plan_from_run(reg: registry.Registry, run: table.EvalRun, db, **filters) -> Plan:
    """续跑用批次冻结下来的筛选条件重建计划；冻结状态或证据对不上就拒绝续跑（在任何请求之前）。"""
    plan = make_plan(reg, run.suite, db, budget=run.budget_usd, approval=(run.notes or {}).get("approval") or "",
                     purpose=run.purpose or "", evidence_dir=Path(run.evidence_dir),
                     **dict((run.notes or {}).get("protocol", {}).get("filters") or {}, **filters))
    problems = verify_resume(run, plan, db)
    if problems:
        raise Refused(f"批次 {run.id} 不能续跑：" + "；".join(problems[:6])
                      + (f"；另有 {len(problems) - 6} 项差异" if len(problems) > 6 else ""))
    return plan
