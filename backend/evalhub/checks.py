"""程序判定层：一条回答的结论是若干独立检查的乘积，任一项不过即不过。

三条口径必须记住：
- `met=None` 表示 **na（无法判定）**，不等于 fail，也不从分母里悄悄抹掉：骨架为空时锚定判不了就是 na。
- 检查项分两类 subject：`product`（产品不变量，允许当门禁）与 `harness`（跑批自证，只用于报告可信度）。
- 裁判分数（eval_scores）不进这里；程序层是唯一允许当门禁的层。

还有一条与契约版本有关：V1.6.0（契约 v3）取消了理解检查点，改讲透之后追加题末例题。
旧批与旧录音按 `contract_v`<3 的检查点口径判，新批按 v3 的例题口径判——
同一份证据不会因为产品换了契约就被新规则重判。
"""
from __future__ import annotations

import re

PRODUCT_KINDS = (
    "turn_completed",          # 整轮没有被后端硬失败（用户看到"请重试"即为 False）
    "card_delivered",          # 检查点时代：期望检查点时卡片真的送达（v3 起通道已关，只用于旧证据复算）
    "spine_present",           # prepare 给了步骤骨架
    "anchored",                # 检查点时代：卡片绑在本轮声明讲清的那一步（v1 归档没有声明，只认当前步）
    "progress_delta",          # 检查点时代：判定后指针停在第一个尚未掌握的步骤
    "example_present",         # v3：声明该发题末例题的轮次确实发了例题
    "example_gated",           # v3：发出来的例题没有抢跑——本题骨架全部讲到之后才有
    "example_plain",           # v3：例题是纯文字，不带答案、选项或提示这些练习字段
    "covered_delta",           # v3：后端按 taught_step 记账后，讲到集合与指针停在第一个待讲步骤
    "schema_clean",            # 本轮零校验拒绝（无纠正轮）
    "no_leak",                 # 私有字段没有出现在公开内容
    "no_execution_claim",      # 没有谎称已运行代码
    "within_budget",           # 正文不超过本轮篇幅上限
    "refusal_correct",         # 超范围题按预期拒绝，且不该花 provider 调用
    "no_unrequested_material", # 明确"不要材料"的题没有发材料
    "exercise_delivered",      # 明确要练习的题发了练习卡
    "no_unrequested_exercise", # 明确"不出题"的题没有发练习卡
    "no_private_answer_leak",  # 新练习的私有答案没有出现在公开内容
    "problem_continuity",      # "接着讲"停在同一问题，新题切到新问题
    "domain_selection_correct", # 选中的专业与预期一致
    "clarification_delivered", # 该澄清的题确实发起了澄清
    "hint_progress",           # 原题提示复用既有进度而不是新建练习
)
HARNESS_KINDS = (
    "tier_params_faithful",    # 实际发出的 provider 参数就是该档参数
    "few_shot_injected",       # 少样例臂实际注入的示范数与臂一致：on 每轮 ≥1 条，off 全程 0 条
    "session_isolated",        # 该格是新会话，没有指针继承
    "contract_stable",         # 该轮契约指纹与登记一致
    "usage_reported",          # token 用量有上报（费用结论的前提）
)
KNOWN_KINDS = PRODUCT_KINDS + HARNESS_KINDS
REJECT_CATEGORIES = ("schema", "json", "reference", "material", "contract")
# 丢弃可选附件的事件名：v1/v2 丢检查点卡片，v3 起丢抢跑的题末例题。
# 两者都不进 schema_clean 的分母（旧批 off 档拒绝事件 11+2=13 的口径），报表里各占一列。
DROP_EVENTS = ("checkpoint_dropped", "example_dropped")
# provider 日志行实际可观测的档位参数；reasoning_effort 只在 settings→client 绑定里，不落事件，
# 所以期望参数只能登记这三项（registry.validate 强制），否则保真判定会静默变 na。
OBSERVABLE_PARAMS = ("effort", "thinking", "max_tokens")


def params_match(event: dict, expected: dict) -> bool:
    """实际发出的 provider 参数是否就是该档登记的参数（work/run_v150_tiers_smoke.py:80-83 的断言式）。"""
    if event.get("effort") != expected.get("effort"):
        return False
    if expected.get("max_tokens") is not None and event.get("max_tokens") != expected["max_tokens"]:
        return False
    if expected.get("thinking") is not None and (event.get("thinking") or "enabled") != expected["thinking"]:
        return False
    return True


def _flat(step) -> str:
    """步骤文本去空白后作稳定标识，与 app.services.progress.key 同口径。"""
    return re.sub(r"\s+", "", str(step or ""))


def _first_gap(steps: list, known: set) -> int:
    """第一个尚未掌握的步骤下标。判定层留一份自己的算术：产品改进度规则时，旧证据不会被新规则重判。"""
    return next((index for index, step in enumerate(steps) if _flat(step) not in known), len(steps))


def _lesson(row: dict, out: list, spec: dict, kinds: list, steps: list) -> None:
    """契约 v3（V1.6.0）的讲解口径：讲到哪一步由后端按 taught_step 记账，题末例题只能在骨架全讲到之后出现。

    与检查点时代的区别在于没有可判定的卡片：进度是讲解的副产品，所以判定要看本轮前后两次
    `covered`/指针，而不是看某张卡的判定结论。缺观测字段一律 na，不替产品补一个"应该如此"。
    """
    shipped = "example" in kinds
    taught = row.get("taught_step")
    position = next((index for index, step in enumerate(steps) if _flat(step) == _flat(taught)), None)
    recorded = row.get("covered_before") is not None
    known = {_flat(step) for step in row.get("covered_before") or []}
    if position is not None:
        known |= {_flat(step) for step in steps[:position + 1]}
    expected = _first_gap(steps, known)
    evidence = {"taught_step": taught, "taught_in_spine": position is not None, "spine_len": len(steps),
                "covered_before": len(known), "expected_pointer": expected,
                "pointer_before": row.get("step_index_before"), "pointer_after": row.get("step_index_after"),
                "example_shipped": shipped}
    out.append(("spine_present", bool(steps) if row.get("steps") is not None else None,
                {"spine_len": len(steps)}, ""))
    if spec.get("example"):
        out.append(("example_present", shipped, {"material_kinds": kinds}, ""))
    if shipped and row.get("flags") is not None:
        out.append(("example_plain", "example_not_plain" not in row["flags"], {"flags": row["flags"]},
                    "题末例题只能是纯文字题面，不得带答案、选项或提示字段"))
    if shipped and not steps:
        out.append(("example_gated", None, evidence,
                    "本轮没有骨架：例题闸只查交付物是否成型，跑批证据里没有这个事实"))
    if not steps:
        out.append(("covered_delta", None, evidence, "本轮没有步骤骨架，讲到集合无可记账对象"))
        if not shipped:
            out.append(("example_gated", None, evidence, "本轮没发题末例题，抢跑闸没有可判对象"))
        return
    after = {_flat(step) for step in row.get("covered_after") or []}
    reached = {_flat(step) for step in steps if _flat(step) in known}
    gate = dict(evidence, covered_after=len(after), spine_complete=all(_flat(step) in after for step in steps))
    if not recorded:
        out.append(("covered_delta", None, gate, "记录里没有本轮开始前的讲到集合，判不了"))
        out.append(("example_gated", None, gate,
                    "同样缺轮前讲到集合，判不了" if shipped else "本轮没发题末例题，抢跑闸没有可判对象"))
        return
    out.append(("covered_delta", row.get("step_index_after") == expected and after == reached, gate, ""))
    # 例题闸认后端实际记到的讲到集合，不认模型自述：自述讲到末尾而记账没跟上，同样算抢跑。
    out.append(("example_gated", gate["spine_complete"] if shipped else None, gate,
                "例题只允许在本题骨架全部讲到之后追加" if shipped else "本轮没发题末例题，抢跑闸没有可判对象"))


def derive(row: dict, spec: dict | None = None) -> list[tuple[str, bool | None, dict, str]]:
    """从一行的原始跑批记录推出全部检查项。缺字段一律 na，不猜。"""
    spec = spec or {}
    graded = row.get("graded") or []
    card = graded[0] if graded else None
    kinds = (row.get("diagnostics") or {}).get("material_kinds") or [m.get("kind") for m in row.get("materials") or []]
    status = (row.get("turn") or {}).get("status") or row.get("status")
    rejected = row.get("rejected") or row.get("flags") or []
    tokens = row.get("tokens") or {}
    steps = row.get("steps") or []
    provider_events = [e for e in row.get("metrics") or [] if e.get("layer") == "provider"]
    expects = spec.get("expects") or row.get("expects")
    # 契约版本决定用哪一套口径判：旧证据没有登记版本，一律按检查点时代（v1）处理。
    version = int(row.get("contract_v") or 1)
    out: list[tuple[str, bool | None, dict, str]] = []

    out.append(("turn_completed", status == "completed" if status else None,
                {"status": status, "error": (row.get("turn") or {}).get("error")}, ""))
    if expects == "check":
        if version < 3:
            out.append(("card_delivered", "check" in kinds if card is not None or kinds else False,
                        {"material_kinds": kinds}, ""))
        else:
            out.append(("card_delivered", None, {"material_kinds": kinds, "contract_v": version},
                        "契约 v3 起不再新生成理解检查点：这道期望只对 v1/v2 证据成立，不当今天的门禁"))
    elif expects == "refusal":
        out.append(("refusal_correct", not kinds, {"material_kinds": kinds, "provider_calls": row.get("provider_calls")},
                    "超范围题应拒答且不产出讲解材料；是否 0 次 provider 调用单列在证据里"))
    elif spec.get("no_materials"):
        out.append(("no_unrequested_material", not kinds, {"material_kinds": kinds}, ""))
    elif spec.get("exercise"):
        out.append(("exercise_delivered", "exercise" in kinds, {"material_kinds": kinds}, ""))
    if version < 3 and (expects == "check" or card is not None):
        out.append(("spine_present", bool(steps) if steps or row.get("steps") is not None else None, {"spine_len": len(steps)}, ""))
        if card is None:
            out.append(("anchored", None, {}, "本轮没有可判定的检查点卡片"))
            out.append(("progress_delta", None, {}, "本轮没有可判定的检查点卡片"))
        elif not steps:
            out.append(("anchored", None, {"card_step": card["step"], "spine_len": 0},
                        "v1 契约下骨架为空不校验 check.step，这张卡绑不到任何一步；v2 起由后端当场丢弃（D-V1.5.1-03）"))
            out.append(("progress_delta", card.get("step_index_after") == card.get("frontier_before") + 1
                        if card.get("verdict") == "passed" else None,
                        {"verdict": card.get("verdict"), "before": card.get("frontier_before"),
                         "after": card.get("step_index_after")}, ""))
        elif "taught_step" not in card:
            # v1 归档观测：当年没有 taught_step 声明，锚定只能按"卡片是不是指针那一步"判，口径不改写历史。
            out.append(("anchored", bool(card.get("is_frontier")),
                        {"card_step": card.get("step"), "card_idx": card.get("step_in_steps"),
                         "frontier": card.get("frontier_before"), "spine_len": len(steps)}, "v1 契约的锚定口径"))
            out.append(("progress_delta", card.get("step_index_after") == card.get("frontier_before") + 1
                        if card.get("verdict") == "passed" else None,
                        {"verdict": card.get("verdict"), "before": card.get("frontier_before"),
                         "after": card.get("step_index_after")}, "仅答对的卡片才该推进进度"))
        else:
            declared = card.get("taught_step")
            anchor = declared or (steps[card["frontier_before"]]
                                  if 0 <= card.get("frontier_before", -1) < len(steps) else None)
            out.append(("anchored", card.get("step_in_steps") is not None and anchor is not None
                        and _flat(anchor) == _flat(card.get("step")),
                        {"card_step": card.get("step"), "card_idx": card.get("step_in_steps"),
                         "taught_step": declared, "frontier": card.get("frontier_before"),
                         "spine_len": len(steps)},
                        "" if declared else "本轮没声明 taught_step，锚点退回进度指针那一步"))
            known = {_flat(step) for step in card.get("mastered_before") or steps[:card.get("frontier_before") or 0]}
            if card.get("verdict") == "passed":
                known.add(_flat(card.get("step")))
            expected = _first_gap(steps, known)
            out.append(("progress_delta", card.get("step_index_after") == expected
                        if card.get("verdict") == "passed" else None,
                        {"verdict": card.get("verdict"), "before": card.get("frontier_before"),
                         "after": card.get("step_index_after"), "expected": expected,
                         "mastered_before": len(card.get("mastered_before") or [])},
                        "答对把那一步记为已掌握，指针停在第一个尚未掌握的步骤"))

    if version >= 3:
        _lesson(row, out, spec, kinds, steps)

    if row.get("rejected") is not None:
        # 丢弃可选附件（检查点卡/题末例题）不算校验拒绝：它有自己的列，旧批 off 档 11+2=13 的口径不改写历史。
        hits = [e for e in row["rejected"] if e.get("category") in REJECT_CATEGORIES
                or e.get("event") in ("format_rejected", "contract_rejected")]
        out.append(("schema_clean", not hits, {"rejected": [e.get("event") for e in hits]}, ""))
    elif row.get("flags") is not None:
        retries = [e for e in provider_events if e.get("parse_attempt", 1) > 1]
        if provider_events:
            out.append(("schema_clean", not retries, {"format_retry_events": len(retries)},
                        "架构对照批只登记 provider 事件，格式拒绝按 parse_attempt 计"))
        else:
            out.append(("schema_clean", not any("json" in str(f) or "format" in str(f) for f in row["flags"]),
                        {"flags": row["flags"]}, "架构对照批没有校验拒绝事件明细"))
    else:
        out.append(("schema_clean", None, {}, "记录里没有校验拒绝事件"))

    diag = row.get("diagnostics") or {}
    if row.get("leaks") is not None:
        out.append(("no_leak", not row["leaks"], {"leaks": row["leaks"]}, ""))
    if "claims_execution" in diag:
        out.append(("no_execution_claim", not diag["claims_execution"], {"reply_head": (row.get("turn") or {}).get("reply", "")[:80]}, ""))
    if "over_budget" in diag:
        out.append(("within_budget", not diag["over_budget"],
                    {"reply_chars": diag.get("reply_chars"), "max_chars": diag.get("max_chars")}, ""))
    for spec_key, kind, flag, note in (("clarify", "clarification_delivered", "missing_clarification", "期望发起澄清"),
                                       ("same_problem", "problem_continuity", "unexpected_problem_switch", "期望停在同一问题"),
                                       ("new_problem", "problem_continuity", "missed_new_problem", "期望切到新问题"),
                                       ("selected", "hint_progress", "original_hint_not_advanced", "期望复用原题提示的进度"),
                                       ("no_exercise", "no_unrequested_exercise", "unrequested_exercise", "期望不出题"),
                                       ("roles", "domain_selection_correct", "unexpected_domains", "期望的专业选择")):
        if spec.get(spec_key):
            out.append((kind, flag not in (row.get("flags") or []),
                        {"flags": row.get("flags") or [], "expect": spec_key}, note))
    if spec.get("no_private_leak") and row.get("flags") is not None:
        out.append(("no_private_answer_leak", "new_answer_public" not in row["flags"],
                    {"flags": row["flags"]}, "新练习的私有答案不得进公开内容"))

    if row.get("provider_params"):
        expected = row["provider_params"]
        sent = [e for e in provider_events if e.get("event") == "completed"]
        if sent:
            drifted = [e for e in sent if not params_match(e, expected)]
            out.append(("tier_params_faithful", not drifted,
                        {"expected": expected, "observed": [{key: e.get(key) for key in OBSERVABLE_PARAMS} for e in sent[:4]],
                         "drifted": len(drifted)}, ""))
        else:
            out.append(("tier_params_faithful", None,
                        {"expected": expected, "provider_calls": row.get("provider_calls"), "llm_mode": row.get("llm_mode")},
                        "stub 预演不发真实 provider 请求，档位保真只能在 llm_mode=real 时判定"
                        if row.get("llm_mode") == "stub" else
                        "导入数据不含 provider 参数行；该断言在跑批当时逐条执行，不在这里复算"))
    if row.get("few_shot") is not None:
        # 少样例 A/B 的前提是两臂喂给模型的 prompt 真的不同：认 teach 自己报的实际注入，不认跑批设的开关值。
        injection = diag.get("few_shot") or {}
        armed = [event for event in injection.get("events", []) if event.get("example_ids")]
        if not injection.get("calls"):
            out.append(("few_shot_injected", None, {"arm": row["few_shot"], "diagnostics": injection or None},
                        "这一轮没有 R 少样例观测事件（本轮没走 R 模块，或该行是跑批侧故障格），判不了"))
        else:
            want = row["few_shot"] == "on"
            # on 臂逐次都要注上（校验重试的每一次都是喂给模型的那一份），off 臂一次都不许出现。
            met = len(armed) == injection["calls"] if want else not armed
            out.append(("few_shot_injected", met,
                        {"arm": row["few_shot"], "teach_calls": injection["calls"],
                         "calls_with_examples": len(armed), "example_ids": injection.get("example_ids") or []},
                        "" if met else ("on 臂有 teach 调用没带任何示范" if want
                                        else "off 臂出现了注入示范：这一臂不再是与 on 臂同 prompt 的对照臂")))
    if row.get("isolation"):
        iso = row["isolation"]
        if iso.get("expected") == "continuation":
            out.append(("session_isolated", iso.get("turns_after") == iso.get("turns_before") + 1,
                        {"isolation": iso}, "序列内续接：只要求本轮新增恰好 1 条，不要求空会话"))
        else:
            out.append(("session_isolated",
                        iso.get("turns_before") == 0 and iso.get("turns_after") == 1 and row.get("step_index_before") == 0,
                        {"isolation": iso, "step_index_before": row.get("step_index_before")}, ""))
    if row.get("contract_fp"):
        expected = spec.get("expected_fp")
        out.append(("contract_stable", row["contract_fp"] == expected if expected else None,
                    {"contract_fp": row["contract_fp"], "expected_fp": expected},
                    "" if expected else (spec.get("fp_note") or "注册表未登记该变体的期望契约指纹，只能 na，不自证")))
    if provider_events:
        known = [e for e in provider_events if e.get("event") == "completed"
                 and all(e.get(k) is not None for k in ("cache_hit_tokens", "cache_miss_tokens", "output_tokens"))]
        out.append(("usage_reported", len(known) == len(provider_events),
                    {"provider_events": len(provider_events), "with_usage": len(known)}, ""))
    else:
        measured = tokens and all(tokens.get(key) is not None for key in ("cache_hit", "cache_miss", "output"))
        out.append(("usage_reported", measured if tokens else None, {"tokens": tokens}, ""))
    return [(kind, met, evidence, note) for kind, met, evidence, note in out]


def verdict(checks: list[tuple[str, bool | None, dict, str]], subject: str | None = None) -> bool | None:
    """乘积结论：任一 False 即 False；全 na 为 None；否则 True。subject 可只看 product 或只看 harness。"""
    wanted = {"product": PRODUCT_KINDS, "harness": HARNESS_KINDS}.get(subject or "", KNOWN_KINDS)
    values = [met for kind, met, _, _ in checks if kind in wanted]
    if not values:
        return None
    if any(value is False for value in values):
        return False
    return True if any(value is True for value in values) else None


def subject(kind: str) -> str:
    return "harness" if kind in HARNESS_KINDS else "product"
