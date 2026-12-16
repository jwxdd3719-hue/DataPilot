"""模型接入：DeepSeek原生JSON用于当前教学流程，普通chat保留给兼容路径。

2026-11-18已用真实deepseek-flash验证json_object；早期D-035的不支持结论仅为历史状态。
原生JSON仍需处理空白/截断并校验Schema、引用和教学契约。只记录用量与标识。
"""
from __future__ import annotations

import json
import hashlib
import time
from threading import RLock
from collections.abc import Callable
from contextvars import ContextVar
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from app.config import settings

_stream_preview: ContextVar[Callable[[str], None] | None] = ContextVar("stream_preview", default=None)

# 各节点共用 system 前缀（固定 → prompt cache 命中；见 §8.1 已验证环境第 3 条）
SYSTEM_PREFIX = (
    "你是 DataPilot 的数据分析智能体。DataPilot 面向大学生，以 SQL 做数据整理、"
    "R 做统计计算与可视化、应用统计学为方法基础。回答使用简体中文，"
    "数值必须来自真实执行结果，绝不编造。"
)


class LLMClient(Protocol):
    def structured(self, prompt: str, schema: type[BaseModel], *, system: str | None = None, node: str = "") -> BaseModel: ...
    def chat(self, messages: list[dict]) -> str: ...


class RealClient:
    """OpenAI 兼容接口；教学chat_json绑定原生JSON与输出上限。

    模型与思考档在构造时按 model_profile 白名单校验，绑定统一走 _model_bindings，
    因此 chat / chat_json 两条路径都遵循同一个全局档位（DeepSeek 默认开启思考）。
    """

    def __init__(self) -> None:
        from langchain_openai import ChatOpenAI

        from app.agents.model_profile import normalize_endpoint

        self._model, self._effort = normalize_endpoint(settings.llm_base_url, settings.llm_model, settings.llm_reasoning_effort)
        if not settings.llm_api_key.strip():
            raise ValueError("真实模式需要配置 LLM_API_KEY")
        self._llm = ChatOpenAI(
            timeout=120,
            max_retries=1,
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=self._model,
            temperature=0,
        )

    def structured(self, prompt: str, schema: type[BaseModel], *, system: str | None = None, node: str = "") -> BaseModel:
        import json
        import re

        schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        ask = (
            f"{prompt}\n\n"
            f"请只输出一个 JSON 对象（不要包含任何其他文字或代码块标记），"
            f"结构必须严格符合以下 JSON Schema：\n{schema_json}"
        )
        sys = (system or SYSTEM_PREFIX) + "\n输出要求：仅输出符合给定 JSON Schema 的 JSON 对象本身。"
        last_err: Exception | None = None
        for attempt in range(2):
            from app.services.cache_metrics import call_scope
            with call_scope(agent=node or "legacy",slot=node or "legacy",parse_attempt=attempt+1):
                text = self.chat([{"role": "system", "content": sys}, {"role": "user", "content": ask}])
            try:
                m = re.search(r"\{.*\}", text, re.S)
                payload = json.loads(m.group(0)) if m else json.loads(text)
                return schema.model_validate(payload)
            except Exception as e:  # noqa: BLE001 —— 解析/校验失败重试一次
                last_err = e
                ask = (
                    f"上次输出无法解析为要求的 JSON（{e}）。"
                    f"请只输出符合以下 JSON Schema 的 JSON 对象：\n{schema_json}\n\n{prompt}"
                )
        raise ValueError(f"LLM 结构化输出解析失败（node={node}）：{last_err}")

    def chat(self, messages: list[dict]) -> str:
        return self._invoke(messages, self._model_bindings())

    def chat_json(self, messages: list[dict], *, timeout: float | None = None) -> str:
        extra = {"response_format": {"type": "json_object"}} if settings.teaching_json_mode else {}
        if timeout is not None:
            extra["timeout"] = timeout
        return self._invoke(messages, self._model_bindings(extra))

    def stream_json(self, messages: list[dict], on_preview: Callable[[str], None]) -> str:
        # The normal invocation remains the boundary for EvalHub's per-request budget check.
        token = _stream_preview.set(on_preview)
        try:
            return self.chat_json(messages)
        finally:
            _stream_preview.reset(token)

    def _model_bindings(self, extra: dict | None = None) -> dict:
        from app.agents import model_profile

        bindings: dict = {
            "max_tokens": model_profile.output_budget(self._model, self._effort, settings.teaching_max_tokens)
        }
        # thinking 不是 openai SDK 的具名参数，作为普通 kwarg 传入会直接 TypeError，必须走 extra_body。
        effort_params = model_profile.effort_params(self._model, self._effort)
        if effort_params:
            bindings["extra_body"] = effort_params
        bindings.update(extra or {})
        return bindings

    def _stream_response(self, messages, bindings, on_preview):
        from app.services.cache_metrics import token_usage

        # Read raw SDK chunks so DeepSeek's cache and reasoning usage fields are retained.
        content = ""
        usage = {}
        finish_reason = None
        request = dict(bindings)
        # Match ChatOpenAI's chat-completions request for the same model profile.
        request["max_completion_tokens"] = request.pop("max_tokens")
        with self._llm.client.create(
            model=self._model, temperature=0, messages=messages,
            stream=True, stream_options={"include_usage": True}, **request,
        ) as stream:
            for chunk in stream:
                if chunk.usage is not None:
                    usage = chunk.usage.model_dump(exclude_none=True)
                for choice in chunk.choices:
                    finish_reason = choice.finish_reason or finish_reason
                    if choice.delta.content:
                        content += choice.delta.content
                        on_preview(content)
        if finish_reason is None:
            raise ValueError("模型输出流提前断开")
        return content, token_usage(usage), finish_reason

    def _invoke(self,messages,bindings=None):
        from app.services.cache_metrics import accumulate_usage,emit,provider_usage
        started=time.monotonic()
        fingerprint=hashlib.sha256(json.dumps(messages,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        effort_params=(bindings or {}).get("extra_body") or {}
        thinking=(effort_params.get("thinking") or {}).get("type")
        if "enable_thinking" in effort_params:
            thinking = "enabled" if effort_params["enable_thinking"] else "disabled"
        on_preview = _stream_preview.get()
        try:
            if on_preview is None or not callable(getattr(getattr(self._llm, "client", None), "create", None)):
                target=self._llm.bind(**bindings) if bindings else self._llm
                out = target.invoke(messages)
                content = str(out.content)
                usage = provider_usage(out)
                finish_reason = (out.response_metadata or {}).get("finish_reason")
            else:
                content, usage, finish_reason = self._stream_response(messages, bindings, on_preview)
        except Exception:
            emit("provider","error",model=self._model,effort=self._effort,prompt_hash=fingerprint,duration_ms=int((time.monotonic()-started)*1000))
            raise
        accumulate_usage(usage)
        emit("provider","completed",model=self._model,effort=self._effort,thinking=thinking,json_mode=bool(bindings and bindings.get("response_format")),
             max_tokens=(bindings or {}).get("max_tokens"),prompt_hash=fingerprint,finish_reason=finish_reason,
             duration_ms=int((time.monotonic()-started)*1000),**usage)
        # 不记录原始提示/回答或reasoning_content。
        return content


class StubClient:
    """确定性应答：tests/fixtures/llm/<node>.json → schema 实例。

    fixture 结构：{"prompt": <样例提示词片段，仅注释用>, "response": {...schema 字段}}
    chat 节点（qr/clarify）用 "response_text"。
    """

    FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "llm"

    def structured(self, prompt: str, schema: type[BaseModel], *, system: str | None = None, node: str = "") -> BaseModel:
        data = self._load(node)
        return schema.model_validate(data["response"])

    def chat(self, messages: list[dict]) -> str:
        instruction=str(messages[0].get("content","")) if messages else ""
        if "AGENT:master" in instruction:
            text=str(messages[-1].get("content",""))
            agent="r" if "R" in text else "statistics" if any(x in text for x in ("回归","模型","统计")) else "sql"
            return json.dumps({"topic":"离线教学示例","jobs":[{"agent":agent,"task":"讲解当前问题"}],"summary":"离线示例不代表真实模型调度。"},ensure_ascii=False)
        if "AGENT:compose" in instruction:
            return json.dumps({"reply":"离线教学汇总示例。"},ensure_ascii=False)
        if messages and "你是 DataPilot，本科生" in str(messages[0].get("content", "")):
            fixture = self._load("teacher")
            response = dict(fixture["response"])
            for action, changes in fixture.get("actions", {}).items():
                if f"当前动作：{action}" in str(messages[0]["content"]):
                    response.update(changes)
            if any(isinstance(msg.get("content"), list) and any(b.get("type") == "image_url" for b in msg["content"]) for msg in messages):
                response["reply"] = "当前为离线预设教学示例，未真实识别图片。\n\n" + response["reply"]
            return json.dumps(response, ensure_ascii=False)
        # 通用问答 fixture（qa_answer / clarify / modify-plan 追问）
        return self._load("chat")["response_text"]

    def _load(self, node: str) -> dict:
        path = self.FIXTURES / f"{node}.json"
        if not path.exists():
            raise FileNotFoundError(
                f"stub fixture 缺失：{path}（LLM_MODE=stub 需要每个节点的固定应答）"
            )
        return json.loads(path.read_text(encoding="utf-8"))


client_lock = RLock()
_client: LLMClient | None = None


def get_llm() -> LLMClient:
    global _client
    with client_lock:
        if _client is None:
            _client = StubClient() if settings.llm_mode == "stub" else RealClient()
        return _client


def reset_llm_cache() -> None:
    """测试用：切换 LLM_MODE 后重置单例。"""
    global _client
    with client_lock:
        _client = None
