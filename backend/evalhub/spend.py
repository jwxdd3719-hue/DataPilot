"""逐请求花费台账：预算认的是发出去过几次请求，不是最后留下几格。

三条口径（D-EV-17 的根据）：

- 每一次 provider 请求记一行，包含校验重试（`parse_attempt`≥2 的那一次也算）与请求已发出但失败的调用
  （`event=error`）。请求发出去就产生了费用，产品没拿到应答不等于上游没算钱；续跑重跑同一格时，
  废掉的那几次照样在台账里，只是不进指标分母。
- 用量上报齐全 → `basis=reported`，按表定单价逐 token 折算；用量缺失 → `basis=conservative`，
  按历史每请求均值补计，绝不当 0。真实批拿不到每请求均值就不许开跑（`Ledger` 构造时直接拒绝）。
- 台账文件 `<evidence_dir>/requests.jsonl` 只增不删，按批归属。续跑沿用同一证据目录，
  重开台账即恢复同批已发生的累计花费，所以 `--budget` 判的是整批累计而不是本次这一段。

预算在**每次请求之前**按高峰价再判一次：把本次请求按最坏情形（每请求历史均值的高峰价）计入之后才比预算。
`reconcile()` 把三方证据对上：逐请求台账 = 库里逐格 + 重跑废掉的请求 + 用量缺失的保守补计。
库里逐格是指标口径（重跑后只留最后一次），台账是钱（废掉的那次也付过了），两者不该混成一个数。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from app.agents import model_profile
from app.config import settings

LEDGER_NAME = "requests.jsonl"
USAGE_KEYS = ("cache_hit_tokens", "cache_miss_tokens", "output_tokens")
TOKEN_KEYS = ("cache_hit", "cache_miss", "output")
REPORTED = "reported"
CONSERVATIVE = "conservative"
CELL_FIELDS = ("case_id", "variant", "round_number")
# 浮点求和顺序的容差：两侧都是同一批 provider 事件按同一顺序折算时才用得上（对账里的恒等式不用它）。
TOLERANCE = 1e-9
# `model_profile.cost_usd` 每笔结果四舍五入到 6 位，批次行存的花费再舍到 8 位：钱这一侧的比较要按这两步舍入给边界。
ROUNDING_UNIT = 5e-7
STORED_ROUNDING_UNIT = 5e-8


class OverBudget(Exception):
    """本次请求按高峰价最坏情形计入后就超预算：请求不许发出。"""


def cell_key(case_id: str = "", variant: str = "", round_number: int = 1) -> str:
    return f"{case_id}/{variant or '-'}/R{round_number}"


def prompt_fingerprint(messages) -> str:
    """与 `RealClient._invoke` 同一个式子：台账里的哈希要能对上 provider 事件里的 prompt_hash。"""
    return hashlib.sha256(json.dumps(messages, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _field(obj, key):
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def read(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


class Ledger:
    """一批一份台账：读盘恢复累计，请求前判预算，请求后无论成败落一行。"""

    def __init__(self, path: Path | str, *, model: str, per_call_usd: dict | None = None,
                 budget_usd: float | None = None, llm_mode: str = "stub"):
        self.path = Path(path)
        self.model = model
        self.profile = model_profile.require(model)
        self.per_call = dict(per_call_usd or {})
        self.budget_usd = budget_usd
        self.llm_mode = llm_mode
        self.current: dict = {}
        self.blocked: str | None = None
        self._rows = read(self.path)
        self.restored = len(self._rows)
        self.restored_usd = list(self.totals())
        if llm_mode == "real" and not self.per_call:
            raise ValueError(f"真实批没有每请求花费均值，保守补计无从算起（{self.path}）；估不出花费就别开跑")

    # -- 读写 --

    @property
    def rows(self) -> list[dict]:
        return self._rows

    def attach(self, **cell) -> None:
        self.current = {key: cell.get(key) for key in CELL_FIELDS}

    def append(self, row: dict) -> dict:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        self.rows.append(row)
        return row

    # -- 花费 --

    def price(self, tokens: dict | None) -> dict:
        if tokens is None:
            return dict(offpeak=float(self.per_call.get("offpeak") or 0.0),
                        peak=float(self.per_call.get("peak") or 0.0))
        cost = self.profile.cost_usd(cache_hit=tokens.get("cache_hit") or 0,
                                     cache_miss=tokens.get("cache_miss") or 0,
                                     output=tokens.get("output") or 0)
        return dict(offpeak=cost["off_peak"], peak=cost["peak"])

    def totals(self) -> tuple[float, float]:
        rows = self.rows
        return (sum((_field(row, "usd") or {}).get("offpeak") or 0.0 for row in rows),
                sum((_field(row, "usd") or {}).get("peak") or 0.0 for row in rows))

    @property
    def conservative_count(self) -> int:
        return sum(1 for row in self.rows if row.get("basis") == CONSERVATIVE)

    @property
    def worst_case_peak(self) -> float:
        return float(self.per_call.get("peak") or 0.0)

    def guard(self) -> None:
        if self.llm_mode != "real" or self.budget_usd is None:
            return
        spent = self.totals()[1]
        projected = spent + self.worst_case_peak
        if projected > self.budget_usd:
            self.blocked = (f"已花累计（高峰）{spent:.6f} + 本次请求最坏情形 {self.worst_case_peak:.6f} "
                            f"= {projected:.6f} 美元，超过预算 {self.budget_usd:.6f} 美元；"
                            f"台账共 {len(self.rows)} 次请求（其中 {self.conservative_count} 次按均值补计）")
            raise OverBudget(self.blocked)

    # -- 请求前后的观测缝 --

    @property
    def events_path(self) -> Path:
        return Path(settings.storage_dir) / "metrics" / "cache.jsonl"

    def mark(self) -> int | None:
        """本次请求之前 cache.jsonl 的字节位置：它写下的 provider 事件就在这一段之后。"""
        return self.events_path.stat().st_size if self.events_path.exists() else None

    def event_after(self, mark: int | None) -> dict | None:
        """取本次请求落下的那条 provider 事件；没有就当用量缺失（保守计入），不猜。"""
        if mark is None or not self.events_path.exists():
            return None
        with self.events_path.open("r", encoding="utf-8", errors="replace") as stream:
            stream.seek(mark)
            tail = stream.read()
        events = [event for event in (json.loads(line) for line in tail.splitlines() if line.strip())
                  if event.get("layer") == "provider"]
        return events[-1] if events else None

    def record(self, *, mark: int | None, messages, bindings, model: str, effort: str,
               error: str | None = None) -> dict:
        event = self.event_after(mark)
        usage = {key: (event or {}).get(key) for key in USAGE_KEYS}
        reported = (event or {}).get("event") == "completed" and all(value is not None for value in usage.values())
        tokens = dict(zip(TOKEN_KEYS, (usage["cache_hit_tokens"], usage["cache_miss_tokens"],
                                       usage["output_tokens"]), strict=True)) if reported else None
        eff = (event or {}).get("effort") or effort
        cell = cell_key(self.current.get("case_id") or "", self.current.get("variant") or "",
                        self.current.get("round_number") or 1)
        row = dict(at=datetime.now(timezone.utc).isoformat(), **{key: self.current.get(key) for key in CELL_FIELDS},
                   cell=cell,
                   event=(event or {}).get("event") or "unlogged",
                   turn_id=(event or {}).get("turn_id"), agent=(event or {}).get("agent"),
                   slot=(event or {}).get("slot"), parse_attempt=(event or {}).get("parse_attempt"),
                   model=(event or {}).get("model") or model, effort=eff,
                   thinking=(event or {}).get("thinking"),
                   max_tokens=(event or {}).get("max_tokens") or (bindings or {}).get("max_tokens"),
                   json_mode=(event or {}).get("json_mode"),
                   prompt_hash=(event or {}).get("prompt_hash") or prompt_fingerprint(messages),
                   duration_ms=(event or {}).get("duration_ms"), basis=REPORTED if reported else CONSERVATIVE,
                   tokens=tokens, usd=self.price(tokens), error=error)
        if event is None:
            row["note"] = "cache.jsonl 里没有这次请求的 provider 事件，用量按每请求均值保守计入"
        return self.append(row)


def patch_billing(ledger: Ledger) -> callable:
    """把 `RealClient._invoke` 包成"请求前判预算、请求后无论成败记一行"，返回还原函数。

    装与拆由 `runner.Harness.configure()/restore()` 负责，与 `recordings.patch_offline()` 同一口径：
    缝由批次自己拥有，调用方不预先打补丁也照样计账，跑完一定拆掉。
    包的是类方法而不是单例——runner 每格都 `reset_llm_cache()`，实例注入第二格就没了。
    """
    from app.agents.llm import RealClient

    original = RealClient._invoke

    def _invoke(self, messages, bindings=None):
        ledger.guard()
        mark = ledger.mark()
        try:
            out = original(self, messages, bindings)
        except BaseException as exc:
            ledger.record(mark=mark, messages=messages, bindings=bindings, model=self._model,
                          effort=self._effort, error=f"{type(exc).__name__}: {str(exc)[:200]}")
            raise
        ledger.record(mark=mark, messages=messages, bindings=bindings, model=self._model, effort=self._effort)
        return out

    RealClient._invoke = _invoke

    def restore() -> None:
        RealClient._invoke = original

    return restore


def reconcile(rows: list[dict], *, items, model: str, summary_usd: dict | None = None) -> dict:
    """三方对账：逐请求台账 / 库里逐格 / 批汇总。对不上就把差异列出来，不含糊过去。

    两条恒等式：
    - 台账 = 上报用量的请求 + 按每请求均值保守补计的请求（记账口径，定义即成立）。
    - 上报用量部分 = 库里逐格（每格最后一次通过的用量） + 重跑或失败废掉的用量（钱付了，但证据不是这一版）。
    库里逐格是指标口径，台账是钱：续跑重跑同一格时两个数本来就该差一段，差在哪一格要指得出来。
    """
    profile = model_profile.require(model)

    def usd(row: dict) -> dict:
        entry = row.get("usd") or {}
        return dict(offpeak=float(entry.get("offpeak") or 0.0), peak=float(entry.get("peak") or 0.0))

    ledger = dict(offpeak=sum(usd(row)["offpeak"] for row in rows), peak=sum(usd(row)["peak"] for row in rows))
    conservative_rows = [row for row in rows if row.get("basis") == CONSERVATIVE]
    conservative = dict(offpeak=sum(usd(row)["offpeak"] for row in conservative_rows),
                        peak=sum(usd(row)["peak"] for row in conservative_rows))
    reported = dict(offpeak=ledger["offpeak"] - conservative["offpeak"], peak=ledger["peak"] - conservative["peak"])

    per_cell: dict[str, dict] = {}
    for row in rows:
        bucket = per_cell.setdefault(row.get("cell") or "?", dict(requests=0, reported=0, conservative=0,
                                                                 tokens=dict.fromkeys(TOKEN_KEYS, 0),
                                                                 usd=dict(offpeak=0.0, peak=0.0)))
        bucket["requests"] += 1
        price = usd(row)
        bucket["usd"]["offpeak"] += price["offpeak"]
        bucket["usd"]["peak"] += price["peak"]
        if row.get("basis") == CONSERVATIVE:
            bucket["conservative"] += 1
            continue
        bucket["reported"] += 1
        for local in TOKEN_KEYS:
            bucket["tokens"][local] += (row.get("tokens") or {}).get(local) or 0

    problems: list[str] = []
    cells: dict[str, dict] = {}
    items_usd = dict(offpeak=0.0, peak=0.0)
    discarded = dict(offpeak=0.0, peak=0.0)
    items_tokens = dict.fromkeys(TOKEN_KEYS, 0)
    excess_tokens = dict.fromkeys(TOKEN_KEYS, 0)
    seen: set[str] = set()
    usage_missing = 0
    for item in items:
        key = cell_key(_field(item, "case_id") or "", _field(item, "variant") or "",
                       _field(item, "round_number") or 1)
        seen.add(key)
        bucket = per_cell.get(key)
        if bucket is None:
            if _field(item, "status") == "completed":
                problems.append(f"{key}：库里有这一格的完成记录，台账里却没有任何请求")
            continue
        tokens = {local: _field(item, f"{local}_tokens") for local in TOKEN_KEYS}
        if any(value is None for value in tokens.values()):
            # 库里没记用量的格（整格失败或未上报）：花费全部由台账负责，这里按 0 参与对照。
            usage_missing += 1
            tokens = dict.fromkeys(TOKEN_KEYS, 0)
        priced = profile.cost_usd(**tokens)
        items_usd["offpeak"] += priced["off_peak"]
        items_usd["peak"] += priced["peak"]
        excess = {local: bucket["tokens"][local] - tokens[local] for local in TOKEN_KEYS}
        if any(value < 0 for value in excess.values()):
            problems.append(f"{key}：库里那格的用量比台账多（{excess}），两份证据不是同一次跑批")
            excess = {local: max(0, value) for local, value in excess.items()}
        dropped = profile.cost_usd(**excess)
        discarded["offpeak"] += dropped["off_peak"]
        discarded["peak"] += dropped["peak"]
        for local in TOKEN_KEYS:
            items_tokens[local] += int(tokens[local] or 0)
            excess_tokens[local] += int(excess[local])
        calls = _field(item, "provider_calls")
        if calls is not None and calls > bucket["requests"]:
            problems.append(f"{key}：库里记 {calls} 次请求，台账只有 {bucket['requests']} 次")
        cells[key] = dict(requests=bucket["requests"], provider_calls=calls,
                          rerun_requests=max(0, bucket["requests"] - (calls or 0)),
                          tokens=bucket["tokens"], item_tokens=tokens, excess_tokens=excess,
                          conservative=bucket["conservative"],
                          usd_ledger=round(bucket["usd"]["peak"], 8), usd_item=round(priced["peak"], 8))
    for key in sorted(set(per_cell) - seen):
        problems.append(f"{key}：台账里有 {per_cell[key]['requests']} 次请求，库里没有对应的格")
    for index, row in enumerate(rows):
        if not row.get("prompt_hash"):
            problems.append(f"台账第 {index + 1} 行缺 prompt_hash，追不回原始 provider 事件")

    # 恒等式在 token 空间判（整数精确）。钱这一侧每一笔都要过 `model_profile.cost_usd` 的六位舍入：
    # 131 笔逐请求价相加，与 60 格"库里价 + 废掉价"分层相加，天生差在 5e-7 × 项数 的量级，
    # 拿 1e-9 去卡它会把舍入噪声报成钱不见了（V1.6.0 真实批 60 格实测差 -0.000005）。
    ledger_tokens = {local: sum(value["tokens"][local] for value in per_cell.values()) for local in TOKEN_KEYS}
    token_gap = {local: ledger_tokens[local] - items_tokens[local] - excess_tokens[local] for local in TOKEN_KEYS}
    money_gap = dict(offpeak=reported["offpeak"] - items_usd["offpeak"] - discarded["offpeak"],
                     peak=reported["peak"] - items_usd["peak"] - discarded["peak"])
    money_terms = len(rows) + 2 * len(per_cell)
    money_tolerance = ROUNDING_UNIT * money_terms
    balanced = not any(token_gap.values()) and max(abs(value) for value in money_gap.values()) <= money_tolerance
    if any(token_gap.values()):
        problems.append(f"恒等式不成立：台账上报用量 {ledger_tokens} ≠ 库里 {items_tokens} + 废掉 {excess_tokens}"
                        f"（token 差 {token_gap}）")
    elif max(abs(value) for value in money_gap.values()) > money_tolerance:
        side = max(money_gap, key=lambda name: abs(money_gap[name]))
        problems.append(f"金额差（{side}）{money_gap[side]:.8f} 美元超过 {money_terms} 次六位舍入的噪声上限 "
                        f"{money_tolerance:.6f}：token 两侧相等，所以这不是舍入，逐格查台账用量与库里用量")
    summary_matches = True
    if summary_usd is not None:
        summary_matches = (abs(float(summary_usd.get("offpeak") or 0.0) - ledger["offpeak"]) <= STORED_ROUNDING_UNIT
                           and abs(float(summary_usd.get("peak") or 0.0) - ledger["peak"]) <= STORED_ROUNDING_UNIT)
        if not summary_matches:
            problems.append(f"批汇总花费 {summary_usd} 与逐请求台账不符（高峰 {ledger['peak']:.8f}）")
    return dict(requests=len(rows), reported=len(rows) - len(conservative_rows),
                conservative=len(conservative_rows), cells=len(per_cell), usage_missing_cells=usage_missing,
                usd_ledger=ledger, usd_reported=reported, usd_conservative=conservative,
                usd_cells=items_usd, usd_discarded=discarded,
                rerun_requests=sum(value["rerun_requests"] for value in cells.values()),
                per_cell=cells, summary_usd=summary_usd, summary_matches=summary_matches,
                token_gap=token_gap, money_gap=money_gap, money_tolerance=money_tolerance,
                money_terms=money_terms,
                balanced=balanced, consistent=balanced and summary_matches and not problems,
                problems=problems)
