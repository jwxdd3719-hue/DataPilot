"""LangGraph只缓存公共教材预处理；不缓存学生问题、路由或教学回复。"""
import hashlib,json,threading
from typing import TypedDict
from langgraph.graph import StateGraph,START,END
from langgraph.types import CachePolicy
from langgraph.cache.memory import InMemoryCache
from app.config import settings
from app.services.cache_metrics import emit

class CorpusState(TypedDict):
    rows:list[dict]
    prepared:list[dict]

def prepare(state):
    from app.services.knowledge import tokens
    return {"prepared":[{**row,"terms":sorted(tokens(row["section"]+" "+row["body"]))} for row in state["rows"]]}

def corpus_key(state):
    return hashlib.sha256(json.dumps({"version":"lexical-corpus-v1","rows":state["rows"]},sort_keys=True,ensure_ascii=False).encode()).hexdigest()

_graph=None
_backend=None
_keys=set()
_lock=threading.Lock()
def prepare_corpus(rows):
    global _graph,_backend
    if not settings.knowledge_cache_enabled:return prepare({"rows":rows})["prepared"]
    with _lock:
        if _graph is None:
            graph=StateGraph(CorpusState)
            graph.add_node("prepare",prepare,cache_policy=CachePolicy(key_func=corpus_key,ttl=300))
            graph.add_edge(START,"prepare");graph.add_edge("prepare",END)
            _backend=InMemoryCache()
            _keys.clear()
            _graph=graph.compile(cache=_backend)
        key=corpus_key({"rows":rows})
        if key not in _keys and len(_keys)>=32:
            _backend.clear();_keys.clear()
        _keys.add(key)
        updates=list(_graph.stream({"rows":rows},stream_mode="updates"))
    result=next(u["prepare"]["prepared"] for u in updates if "prepare" in u)
    hit=any(u.get("__metadata__",{}).get("cached") for u in updates)
    emit("node","public_corpus",hit=bool(hit),corpus_key=corpus_key({"rows":rows}),documents=len(rows))
    return result
