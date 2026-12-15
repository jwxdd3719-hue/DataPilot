"""分层缓存审计：只存用量/标识/摘要哈希，不存请求、回答、题图或密钥。"""
import contextvars,json,logging,threading,time
from contextlib import contextmanager
from datetime import datetime,timezone
from app.config import settings

_scope=contextvars.ContextVar("llm_metric_scope",default={})
_usage=contextvars.ContextVar("llm_usage_accumulator",default=None)
_token_fields=("input_tokens","cache_hit_tokens","cache_miss_tokens","output_tokens","reasoning_tokens")
_lock=threading.Lock()
@contextmanager
def call_scope(**values):
    token=_scope.set({**_scope.get(),**values})
    try:yield
    finally:_scope.reset(token)

@contextmanager
def usage_scope():
    """在一次 Agent 调用内累加各次 provider 往返的用量，供调用方落到调用记录上。"""
    accumulator={"calls":0,"calls_without_usage":0,**{field:0 for field in _token_fields}}
    token=_usage.set(accumulator)
    try:yield accumulator
    finally:_usage.reset(token)

def accumulate_usage(fields):
    accumulator=_usage.get()
    if accumulator is None:return
    accumulator["calls"]+=1
    if fields.get("input_tokens") is None:accumulator["calls_without_usage"]+=1
    for field in _token_fields:
        accumulator[field]+=fields.get(field) or 0

def emit(layer,event,**fields):
    if not settings.cache_metrics_enabled:return
    row={"at":datetime.now(timezone.utc).isoformat(),"layer":layer,"event":event,**_scope.get(),**fields}
    try:
        path=settings.storage_dir/"metrics"/"cache.jsonl"
        with _lock:
            path.parent.mkdir(parents=True,exist_ok=True)
            with path.open("a",encoding="utf-8") as f:f.write(json.dumps(row,ensure_ascii=False)+"\n")
    except OSError:logging.getLogger(__name__).warning("缓存指标写入失败，不影响教学请求")

def provider_usage(message):
    raw=(message.response_metadata or {}).get("token_usage") or {}
    usage=message.usage_metadata or {}
    return token_usage(raw, usage)


def token_usage(raw, usage=None):
    usage=usage or {}
    hit=raw.get("prompt_cache_hit_tokens")
    if hit is None:hit=(raw.get("prompt_tokens_details") or {}).get("cached_tokens")
    if hit is None:hit=(usage.get("input_token_details") or {}).get("cache_read")
    total=raw.get("prompt_tokens",usage.get("input_tokens"))
    miss=raw.get("prompt_cache_miss_tokens")
    if miss is None and total is not None and hit is not None:miss=total-hit
    reasoning=raw.get("reasoning_tokens")
    if reasoning is None:reasoning=(raw.get("completion_tokens_details") or {}).get("reasoning_tokens")
    if reasoning is None:reasoning=(usage.get("output_token_details") or {}).get("reasoning")
    return {"input_tokens":total,"output_tokens":raw.get("completion_tokens",usage.get("output_tokens")),"cache_hit_tokens":hit,"cache_miss_tokens":miss,"reasoning_tokens":reasoning}
