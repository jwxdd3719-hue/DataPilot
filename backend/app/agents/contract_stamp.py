"""教学契约指纹：把影响模型输出的固定文本、契约代码与开关折叠成一个可追溯标识。

用途是让每一份生成材料和每一轮生产调用都能回答"当时是按哪一版契约生成的"，
这样修改提示词、篇幅规则或少样例开关之后，旧练习与旧评测证据不会被新规则重判。
指纹只覆盖固定前缀与代码形态，不含学生内容、密钥或连接串。
"""
import hashlib
import inspect
import json

from app.config import settings

# v2（V1.5.1）：检查点必须绑定本轮 taught_step，进度改成“已掌握集合 + 第一个待补步骤”。
# v3（V1.6.0）：取消理解检查点，改为讲透做完后追加题末例题；进度改成“讲到哪一步”，篇幅上限放宽到 20000。
# 旧版本号生成的材料与旧评测证据按旧规则判定，不用新契约重判。
SCHEMA_VERSION = 3

# 会进入输出但不应出现在指纹里的配置；命名保留以便测试反向断言。
SECRET_FIELDS = ("llm_api_key", "secret_key", "database_url")

_SETTING_FIELDS = (
    "agent_architecture",
    "teaching_json_mode",
    "teaching_max_tokens",
    "teaching_r_few_shot_enabled",
    "rag_enabled",
    "knowledge_cache_enabled",
    "llm_mode",
    "llm_model",
    "llm_reasoning_effort",
)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def settings_view() -> dict:
    """仅取影响教学输出的开关，绝不包含密钥或数据源。"""
    return {name: getattr(settings, name) for name in _SETTING_FIELDS}


def _collect() -> dict:
    # 延迟导入：本模块会被 orchestrator 与 learning 复用，模块级导入会形成循环依赖。
    from app.services import turn_memory, learner_profile, forgetting, learning_topics
    from app.agents import orchestrator as orchestrator_module
    from app.agents import single as single_module
    from app.agents import prober
    from app.agents import sql_context, teaching_policy as policy
    from app.agents.orchestrator import MASTER, Plan, ROLES
    from app.agents.r_few_shot import EXAMPLES
    from app.agents.single import PREPARE, PRIVATE_RULES, UnifiedReply
    from app.agents.teaching import SYSTEM, TeachingReply

    few_shot = json.dumps(
        {key: [example.task, example.code, example.check] for key, example in sorted(EXAMPLES.items())},
        ensure_ascii=False,
    )
    schemas = json.dumps(
        {
            "plan": Plan.model_json_schema(),
            "reply": TeachingReply.model_json_schema(),
            "unified": UnifiedReply.model_json_schema(),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return {
        # 文本组件：改动可直接归因到某一段提示词。
        "system": SYSTEM,
        "rules": policy.RULES,
        "master": MASTER,
        "prepare": PREPARE,
        "private_rules": PRIVATE_RULES,
        "roles": json.dumps(ROLES, ensure_ascii=False, sort_keys=True),
        "few_shot": few_shot,
        # 代码形态：篇幅/句数/公式边界等约束在代码里拼装，仅比文本会漏掉顺序变化。
        "turn_memory": inspect.getsource(turn_memory),
        "learner_profile": inspect.getsource(learner_profile),
        "forgetting": inspect.getsource(forgetting),
        "learning_topics": inspect.getsource(learning_topics),
        "policy_code": inspect.getsource(policy),
        "sql_context_code": inspect.getsource(sql_context),
        "single_code": inspect.getsource(single_module) + inspect.getsource(prober),
        "orchestrator_code": inspect.getsource(orchestrator_module),
        "schemas": schemas,
        "settings": json.dumps(settings_view(), ensure_ascii=False, sort_keys=True),
    }


_CACHE: dict | None = None


def parts(*, refresh: bool = False) -> dict:
    """完整组件文本；仅在进程内缓存，代码热更新后由调用方显式 refresh。"""
    global _CACHE
    if _CACHE is None or refresh:
        _CACHE = _collect()
    return _CACHE


def stamp(*, refresh: bool = False) -> dict:
    """可入库的紧凑指纹：版本、总指纹、逐组件短哈希与开关快照。"""
    component = parts(refresh=refresh)
    return {
        "v": SCHEMA_VERSION,
        "fp": _sha(json.dumps(component, ensure_ascii=False, sort_keys=True))[:16],
        "parts": {name: _sha(text)[:8] for name, text in component.items()},
        "settings": settings_view(),
    }


def fingerprint() -> str:
    return stamp()["fp"]


def ref() -> dict:
    """入库用的紧凑引用；完整组件哈希只在离线排错时重算，不随材料进入模型上下文。"""
    stamped = stamp()
    return {"v": stamped["v"], "fp": stamped["fp"]}


def diff(before: dict, after: dict) -> list:
    """列出发生变化的组件名，供报告与排错使用。"""
    return sorted(name for name in set(before["parts"]) | set(after["parts"])
                  if before["parts"].get(name) != after["parts"].get(name))
