"""Ephemeral public drafts. The database is authoritative for finished turns."""
import asyncio
import json
from collections.abc import AsyncIterator, Callable
from threading import Lock
from time import monotonic

from pydantic_core import from_json
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.db import models as m
from app.db.base import SessionLocal

_drafts: dict[str, str] = {}
_listeners: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}
_lock = Lock()
_MAX_PREVIEW_SOURCE = 120_000


def _wake(turn_id: str) -> None:
    # Called with _lock held. A disconnected browser must never interrupt generation.
    for loop, event in _listeners.get(turn_id, ()):
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:
            continue


def start(turn_id: str) -> None:
    with _lock:
        _drafts[turn_id] = ""
        _wake(turn_id)


def finish(turn_id: str) -> None:
    with _lock:
        _drafts.pop(turn_id, None)
        _wake(turn_id)


def clear(turn_id: str) -> None:
    with _lock:
        if turn_id in _drafts:
            _drafts[turn_id] = ""
            _wake(turn_id)


def reply_preview(turn_id: str, reply_limit: int) -> Callable[[str], None]:
    """Extract just the top-level reply, including a partially received string."""
    next_update = 0.0

    def publish(source: str) -> None:
        nonlocal next_update
        now = monotonic()
        if now < next_update or len(source) > _MAX_PREVIEW_SOURCE:
            return
        next_update = now + 0.016
        try:
            response = from_json(source, allow_partial="trailing-strings")
        except ValueError:
            return
        reply = response.get("reply") if isinstance(response, dict) else None
        if isinstance(reply, str):
            with _lock:
                preview = reply[:reply_limit]
                if turn_id in _drafts and _drafts[turn_id] != preview:
                    _drafts[turn_id] = preview
                    _wake(turn_id)

    return publish


def _turn_pending(turn_id: str) -> bool:
    with SessionLocal() as db:
        status = db.scalar(select(m.LearningTurn.status).where(m.LearningTurn.id == turn_id))
    return status == "processing"


def _event(payload: dict) -> str:
    return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"


async def events(turn_id: str) -> AsyncIterator[str]:
    changed = asyncio.Event()
    listener = (asyncio.get_running_loop(), changed)
    last_draft = ""
    with _lock:
        _listeners.setdefault(turn_id, set()).add(listener)
    try:
        yield ": connected\n\n"
        last_heartbeat = monotonic()
        while True:
            changed.clear()
            with _lock:
                draft = _drafts.get(turn_id)
            if draft is None and not await run_in_threadpool(_turn_pending, turn_id):
                yield _event({"type": "done"})
                return
            if draft is not None and draft != last_draft:
                last_draft = draft
                yield _event({"type": "preview", "text": draft})
            if monotonic() - last_heartbeat >= 10:
                yield ": heartbeat\n\n"
                last_heartbeat = monotonic()
            try:
                await asyncio.wait_for(changed.wait(), timeout=1 if draft is None else 10)
            except TimeoutError:
                pass
    finally:
        with _lock:
            listeners = _listeners[turn_id]
            listeners.discard(listener)
            if not listeners:
                del _listeners[turn_id]
