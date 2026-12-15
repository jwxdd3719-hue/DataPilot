"""确定性回放：把真实批里已归档的模型应答变成脱网的 provider 替身，0 请求 0 花费。

口径先说清楚（这是回放能声称什么、不能声称什么的边界）：

- provider 原始字节从未归档（`app/agents/llm.py:116` 只留用量与摘要哈希），
  所以回放的 accepted 应答取自 `learning_agent_calls.result`——后端**校验通过后的模型输出**，
  字段逐字相同，但重新序列化成 JSON；围栏、空白、键序这类字节差异不可恢复，写在 `provenance` 里。
- 被拒的那几次往返，原文同样没归档，只留下拒绝事件（category/parse_attempt/detail）。
  构建脚本按拒绝原因反向造一条会触发**同一句拒绝理由**的应答，`provenance` 标 `synthesized_*`，
  并在构建时真的跑一遍后端校验，确认拒绝理由与归档逐字相等；对不上就不写进回放。
- 回放批一律 `llm_mode=stub`：不发请求、不产生 `layer="provider"` 事件，
  因此 `contract_stable`/`tier_params_faithful`/`usage_reported` 只能是 na（指纹里含 llm_mode）。
  回放能对照的是产品侧可观测事实：交付了什么材料、讲到哪一步、进度指针、拒绝事件、篇幅与例题闸。
  语料录于 v1 契约（检查点时代）：v3 起卡片不再产出，逐格关系由 `gate_status()` 声明，不靠注释维持。
- 检索也钉在归档值上（录音里的 `retrievals`）：教材库在真实批之后还会增补，重新检索会漂出别的片段集，
  归档应答的 `source_ids` 就过不了引用闸。回放测的是消息生成与判定层，检索质量仍由真实批负责。

用例文本一律来自注册表里的合成题；`cross_check()` 会逐字比对，防止真实学生对话混进仓库。
"""
from __future__ import annotations

import contextlib
import json
import re
from pathlib import Path

from evalhub import registry

KIND = "evalhub-recording-v1"
EVALS_DIR = registry.EVALS_DIR
RECORDINGS_DIR = EVALS_DIR / "recordings"
SCHEMA_SLOTS = ("single_prepare", "single_teach", "master", "compose")
# 提示词里没有槽位名，只能按各节点指令的稳定标记认槽（照 StubClient.chat 的既有做法）。
SLOT_MARKERS = (("single_prepare", "只返回Plan JSON"), ("master", "AGENT:master"),
                ("compose", "AGENT:compose"), ("single_teach", "标识AGENT:single"))
FINAL_KEYS = ("outcome", "payload", "raw", "provenance", "rejection")
# 录音按 2026-11-22 的 v1 闸录制；v2 起卡片必须绑定本轮 taught_step；v3（V1.6.0）关掉理解检查点通道，
# 改讲透之后追加题末例题。`gate_status` 回答的是"这份语料放进**今天**的后端还剩什么"，所以只按当前契约分类；
# v1/v2 时代 7/3/7/1 的拆分（含"骨架为空当场丢卡"）是历史观测，记在 docs/DECISIONS.md（D-V1.5.1-03）。
GATE_REPLAY = "replay"                  # 归档应答今天照样过闸，且交付物仍在：逐格与观测全等
GATE_CORRECTION = "correction"          # 今天要先纠正一次；真实批没发过这一次，回放只能停在 ReplayExhausted
GATE_NO_CARD = "no_card"        # 本轮没录任何结构化交付物
GATE_CHANNEL_CLOSED = "card_retired"  # v3：讲解正文照样过闸，但检查点通道已关，卡片与它的判定结论只剩归档观测


class ReplayMissing(Exception):
    """要的录音不在盘上：宁可不跑，也不拿默认 stub 应答假装回放成功。"""


class ReplayUnknownSlot(Exception):
    """产品这次问了一个录音里没有的槽位：回放不猜答案。"""


class ReplayExhausted(Exception):
    """该槽位的往返次数用尽：真实批只发了这么多次，多出来的不编造。"""


class ReplayRetrievalMissing(Exception):
    """录音没带这一路的检索命中集：检索一漂，归档的 source_ids 就过不了引用闸。"""


def recording_id(suite: str, case: str, variant: str, round_number: int) -> str:
    return f"{suite}__{case}__{variant}__r{round_number}"


def path_for(rid: str, directory: Path | None = None) -> Path:
    return (directory or RECORDINGS_DIR) / f"{rid}.json"


def list_ids(directory: Path | None = None) -> list[str]:
    folder = directory or RECORDINGS_DIR
    return sorted(path.stem for path in folder.glob("*.json")) if folder.exists() else []


def load(rid: str, directory: Path | None = None) -> dict:
    path = path_for(rid, directory)
    if not path.exists():
        raise ReplayMissing(f"没有 {rid} 的回放：{path}")
    return json.loads(path.read_text(encoding="utf-8"))


def load_for(cell: dict, suite: str, directory: Path | None = None) -> dict:
    return load(recording_id(suite, cell["case"]["id"], cell["variant"], cell["round_number"]), directory)


def slot_of(prompt: list[dict]) -> str:
    system = "\n".join(str(item.get("content", "")) for item in prompt if item.get("role") == "system")
    for slot, marker in SLOT_MARKERS:
        if marker in system:
            return slot
    head = re.sub(r"\s+", " ", system)[:80]
    raise ReplayUnknownSlot(f"提示词里没有已知槽位标记：{head}")


def attempts(recording: dict) -> dict[str, list[dict]]:
    return {call["slot"]: list(call["attempts"]) for call in recording["calls"]}


class ReplayClient:
    """按 (case, slot) 依次吐出录好的应答；一次网络也不发。"""

    def __init__(self, recording: dict):
        self.recording = recording
        self.case_id = recording["id"]
        self.pending = attempts(recording)
        self.consumed: dict[str, int] = {slot: 0 for slot in self.pending}
        self.retrievals = [dict(entry) for entry in recording.get("retrievals") or []]
        self.limit: str | None = None

    def retrieve(self, domain: str, query: str, *, context: str = "", task: str = "") -> dict:
        """把检索钉在归档那一轮的命中集上：KB 之后有增补，重跑检索会让引用闸拒绝归档应答。"""
        for position, entry in enumerate(self.retrievals):
            if entry.get("domain") == domain:
                return self.retrievals.pop(position)
        raise ReplayRetrievalMissing(f"{self.case_id} 没有 {domain} 这一路的检索命中集，"
                                     f"剩 {len(self.retrievals)} 路可用")

    def chat(self, messages: list[dict]) -> str:
        slot = slot_of(messages)
        queue = self.pending.get(slot)
        if queue is None:
            raise ReplayUnknownSlot(f"{self.case_id} 没录 {slot} 槽，产品却问了它")
        if not queue:
            self.limit = (f"{self.case_id} 的 {slot} 槽只录了 {self.consumed[slot]} 次往返，"
                          f"第 {self.consumed[slot] + 1} 次没有录音")
            raise ReplayExhausted(self.limit)
        entry = queue.pop(0)
        self.consumed[slot] += 1
        raw = entry.get("raw")
        return raw if raw is not None else json.dumps(entry["payload"], ensure_ascii=False)

    chat_json = chat

    def structured(self, prompt: str, schema, *, system: str | None = None, node: str = ""):
        raise ReplayUnknownSlot(f"{self.case_id} 只录了 chat 通道，结构化调用（node={node}）不在回放范围内")

    @property
    def calls(self) -> int:
        return sum(self.consumed.values())

    @property
    def unused(self) -> dict[str, int]:
        return {slot: len(queue) for slot, queue in self.pending.items() if queue}


_client: ReplayClient | None = None


def select(recording: dict | str | None) -> None:
    """切到某一格的录音；None 表示不再回放（交回原 StubClient 行为）。"""
    global _client
    if isinstance(recording, dict):
        _client = ReplayClient(recording)
    elif isinstance(recording, str):
        _client = ReplayClient(load(recording))
    else:
        _client = None


def current() -> ReplayClient | None:
    return _client


def harness_limit(turn: dict) -> str | None:
    """回放里产品轮次失败，先问是不是录音用尽：那是证据的边界，不是产品的错。

    产品只把失败写成一句面向学生的提示，异常类型到不了批次，所以认回放客户端留下的 limit。
    """
    client = current()
    return client.limit if client is not None and client.limit and turn.get("status") == "error" else None


def accepted_teach(recording: dict) -> dict | None:
    """本轮最后一条被采纳的 teach 应答原文（模型输出，不含后端补的观测键）。"""
    for call in reversed(recording.get("calls") or []):
        if call.get("slot") == "single_teach":
            attempts = call.get("attempts") or []
            return attempts[-1].get("payload") if attempts else None
    return None


def gate_status(recording: dict) -> tuple[str, str]:
    """把归档的 accepted 应答放进今天的契约里判一次：这条录音还能给今天的产品剩下什么。

    v3 起的检查点通道是关的：一条只带 `check` 的归档应答，讲解正文照样过闸，但卡片不再产出、
    判定结论不再产生、被拒的那几次 `check` 校验往返也复现不出来——那一格只能算修复前观测。
    """
    from app.agents import teaching_policy as policy

    observed = recording.get("observed") or {}
    payload = accepted_teach(recording)
    if payload is None:
        return GATE_NO_CARD, "这一格没有可判的 accepted teach 应答"
    steps = observed.get("steps") or []
    rules = policy.contract(recording["student_text"], action=recording.get("action", "message"),
                            domain=recording.get("domain"), steps=steps,
                            covered=steps[:observed.get("step_index_before", 0)])
    problem = policy.violation(payload, rules)
    if problem is not None:
        return GATE_CORRECTION, problem
    if payload.get("example"):
        return GATE_REPLAY, "题末例题按今天的闸照样合格"
    if not payload.get("check"):
        return GATE_NO_CARD, "本轮没录结构化交付物"
    return GATE_CHANNEL_CLOSED, ("讲解正文按 v3 的闸照样合格；理解检查点通道已关，这张卡与它的判定结论不再产出，"
                                 "归档卡片只作为 v1 契约下的观测引用")


def gate_summary(directory: Path | None = None) -> dict[str, list[str]]:
    """按今天的闸给整份语料分类，回报哪些格子只能作为修复前观测引用。"""
    out: dict[str, list[str]] = {}
    for rid in list_ids(directory):
        status, _ = gate_status(load(rid, directory))
        out.setdefault(status, []).append(rid)
    return {key: sorted(value) for key, value in sorted(out.items())}


def patch_offline() -> callable:
    """把两条会随环境漂的通道钉在归档值上，返回还原函数。

    装与拆由 `runner.Harness.configure()/restore()` 负责（回放批自己拥有通道）：
    只在测试夹具里打一次补丁，CLI `run --replay` 就会静默掉回 StubClient 默认应答，还照样盖 `replay` 戳。

    1. 应答通道：`StubClient.chat/chat_json` 换成回放客户端。换的是类方法而不是单例——
       runner 每格都会 `reset_llm_cache()`（app/agents/llm.py 的 get_llm 全局缓存），单例注入第二格就没了。
    2. 检索通道：`app.agents.single.retrieve` 返回录音里归档的命中集。教材库在真实批之后还会增补，
       重新检索会漂出不同的片段集，归档应答里的 `source_ids` 就过不了引用闸（orchestrator.py:115）。
    """
    from app.agents import single as single_agent
    from app.agents.llm import StubClient

    original = (StubClient.chat, getattr(StubClient, "chat_json", None), StubClient.structured,
                single_agent.retrieve)

    def chat(self, messages):
        if _client is None:
            return original[0](self, messages)
        return _client.chat(messages)

    def retrieve(domain, query, *, context="", task=""):
        if _client is None:
            return original[3](domain, query, context=context, task=task)
        return _client.retrieve(domain, query, context=context, task=task)

    StubClient.chat = chat
    StubClient.chat_json = chat
    single_agent.retrieve = retrieve

    def structured(self, prompt, schema, *, system=None, node=""):
        if _client is None:
            return original[2](self, prompt, schema, system=system, node=node)
        return _client.structured(prompt, schema, system=system, node=node)

    StubClient.structured = structured

    def restore() -> None:
        StubClient.chat = original[0]
        if original[1] is None:
            with contextlib.suppress(AttributeError):
                del StubClient.chat_json
        else:
            StubClient.chat_json = original[1]
        StubClient.structured = original[2]
        single_agent.retrieve = original[3]
        select(None)

    return restore


@contextlib.contextmanager
def replaying(recording: dict | str):
    """单格回放上下文：装录音、还原被钉住的通道，出去后把全局指针清空。"""
    restore = patch_offline()
    select(recording)
    try:
        yield current()
    finally:
        restore()


def _validate_payload(slot: str, payload: dict) -> list[str]:
    """accepted 应答必须能过它当初通过的那个 Schema。"""
    problems = []
    try:
        if slot == "single_prepare":
            from app.agents.orchestrator import Plan
            Plan.model_validate(payload)
        elif slot == "single_teach":
            from app.agents.single import UnifiedReply
            UnifiedReply.model_validate(payload)
        elif slot == "compose":
            from app.agents.orchestrator import Composition
            Composition.model_validate(payload)
    except Exception as exc:  # 录制本身坏掉时，把原因写在问题清单里，不抛栈
        problems.append(f"{slot} 的 accepted 应答过不了 Schema：{type(exc).__name__}: {str(exc)[:160]}")
    return problems


def problems(recording: dict, *, rid: str | None = None) -> list[str]:
    """静态体检：结构、槽位、尝试顺序、拒绝块、Schema 可校验性。"""
    issues = []
    if recording.get("kind") != KIND:
        issues.append(f"kind 必须是 {KIND}，实为 {recording.get('kind')!r}")
    expected = rid or recording.get("id")
    if recording.get("id") != expected:
        issues.append(f"id 与文件名不一致：{recording.get('id')!r} vs {expected!r}")
    for key in ("suite", "case", "variant", "round", "student_text", "fidelity", "provenance", "observed"):
        if key not in recording:
            issues.append(f"缺字段：{key}")
    for entry in recording.get("retrievals") or []:
        if not entry.get("documents") and entry.get("status") == "hit":
            issues.append(f"{recording.get('id')}：检索记成 hit 却没有文档")
        if "domain" not in entry or "status" not in entry:
            issues.append(f"{recording.get('id')}：检索条目缺 domain/status")
    seen = []
    for call in recording.get("calls", []):
        slot = call.get("slot")
        if slot not in SCHEMA_SLOTS:
            issues.append(f"未知槽位：{slot!r}")
            continue
        if slot in seen:
            issues.append(f"同一槽位录了多段：{slot}")
        seen.append(slot)
        queue = call.get("attempts") or []
        if not queue:
            issues.append(f"{slot} 没有任何 attempt")
            continue
        outcomes = [entry.get("outcome") for entry in queue]
        if outcomes[-1] != "accepted":
            issues.append(f"{slot} 的最后一次尝试必须是 accepted，实为 {outcomes[-1]!r}")
        if outcomes.count("accepted") != 1:
            issues.append(f"{slot} 必须恰好一次 accepted，实为 {outcomes.count('accepted')} 次")
        for index, entry in enumerate(queue, start=1):
            unknown = sorted(set(entry) - set(FINAL_KEYS))
            if unknown:
                issues.append(f"{slot} 第 {index} 次尝试有多余键：{unknown}")
            if entry.get("outcome") == "accepted" and entry.get("payload") is None and entry.get("raw") is None:
                issues.append(f"{slot} 第 {index} 次尝试既无 payload 也无 raw")
            if entry.get("outcome") == "rejected":
                if not entry.get("rejection"):
                    issues.append(f"{slot} 第 {index} 次被拒但没有 rejection 块")
                elif entry["rejection"].get("parse_attempt") not in (None, index):
                    issues.append(f"{slot} 第 {index} 次被拒的 parse_attempt 记成 "
                                  f"{entry['rejection'].get('parse_attempt')}，与尝试序号不符")
                if not entry.get("provenance", "").startswith("synthesized"):
                    issues.append(f"{slot} 第 {index} 次被拒应答没标 synthesized 来源")
            if entry.get("outcome") == "accepted" and slot in SCHEMA_SLOTS:
                issues += _validate_payload(slot, entry.get("payload") or {})
    return issues


def cross_check(recording: dict, reg: registry.Registry) -> list[str]:
    """题面必须逐字等于注册表里的合成题，且不能凭空多出真实对话内容。"""
    issues = []
    case = reg.cases.get(recording.get("case"))
    if case is None:
        return [f"回放 {recording.get('id')} 的用例不在注册表：{recording.get('case')!r}"]
    if recording.get("student_text") != case["text"]:
        issues.append(f"回放 {recording.get('id')} 的题面与注册表不一致，必须重新构建")
    if recording.get("suite") not in reg.suites:
        issues.append(f"回放 {recording.get('id')} 的 suite 不在注册表：{recording.get('suite')}")
    if recording.get("variant") not in reg.suites.get(recording.get("suite"), {}).get("variants", []):
        issues.append(f"回放 {recording.get('id')} 的变体不在 suite 矩阵里：{recording.get('variant')}")
    card = next((entry for call in recording.get("calls", []) for entry in reversed(call.get("attempts", []))
                 if entry.get("outcome") == "accepted" and (entry.get("payload") or {}).get("check")), None)
    if card:
        check = card["payload"]["check"]
        if len(check["choices"]) != len(check["misreads"]):
            issues.append(f"回放 {recording.get('id')} 的卡片 choices/misreads 数量不一致")
        if not 0 <= check["answer"] < len(check["choices"]):
            issues.append(f"回放 {recording.get('id')} 的卡片答案索引越界")
    return issues


def read_all(directory: Path | None = None) -> dict[str, dict]:
    return {rid: load(rid, directory) for rid in list_ids(directory)}


def check_all(reg: registry.Registry | None = None, directory: Path | None = None) -> tuple[list[str], dict]:
    """全部录音的静态体检：结构 + 注册表对照。CLI 与 pytest 共用。"""
    reg = reg or registry.load()
    issues: list[str] = []
    summary = {"recordings": 0, "round_trips": 0, "replayed_cards": 0, "rejected_attempts": 0, "suite": {}}
    for rid, recording in read_all(directory).items():
        summary["recordings"] += 1
        issues += [f"{rid}：{text}" for text in problems(recording, rid=rid)]
        issues += cross_check(recording, reg)
        trips = sum(len(call.get("attempts") or []) for call in recording.get("calls", []))
        summary["round_trips"] += trips
        summary["rejected_attempts"] += sum(1 for call in recording.get("calls", [])
                                            for entry in call.get("attempts", []) if entry.get("outcome") == "rejected")
        summary["replayed_cards"] += 1 if (recording.get("observed") or {}).get("cards") else 0
        summary["suite"][recording.get("suite") or "?"] = summary["suite"].get(recording.get("suite") or "?", 0) + 1
    return issues, summary
