"""AI fast path: explanation-only messages skip the worker queue.

A message classified as ``ai_only`` (no sandbox, no plan) is executed
immediately in a background thread inside the web process instead of waiting
for the next worker dispatch cycle. While it starts, the task sits in the
transient ``fast`` status so a concurrent worker cycle can never dispatch the
same task twice; if no executor slot is free the task is demoted back to
``queued`` and the normal worker path takes over. Sandbox requests never use
the fast path.

Streaming providers record their partial text in an in-memory buffer so the
SSE stream endpoint can forward tokens while the call is in flight. The
buffer is bounded by the providers' max_output_tokens and pruned after an
hour.
"""
from __future__ import annotations

import threading
import time

from sqlalchemy.orm import Session, sessionmaker

from .models import Task

FAST_STATUS = "fast"
FAST_STALE_SECONDS = 60.0

_buffer_lock = threading.Lock()
_partials: dict[str, tuple[float, list[str]]] = {}


def record_chunk(task_id: str, text: str) -> None:
    with _buffer_lock:
        entry = _partials.get(task_id)
        chunks = entry[1] if entry else []
        chunks.append(text)
        _partials[task_id] = (time.time(), chunks)


def partial_text(task_id: str) -> str:
    with _buffer_lock:
        entry = _partials.get(task_id)
        return "".join(entry[1]) if entry else ""


def drop(task_id: str) -> None:
    with _buffer_lock:
        _partials.pop(task_id, None)


def prune(max_age: float = 3600.0) -> None:
    cutoff = time.time() - max_age
    with _buffer_lock:
        for key in [key for key, (stamp, _) in _partials.items() if stamp < cutoff]:
            _partials.pop(key, None)


def _demote(session_factory: sessionmaker, task_id: str) -> None:
    """Return a still-fast task to the normal worker queue."""
    try:
        with session_factory() as session:
            task = session.get(Task, task_id)
            if task is not None and task.status == FAST_STATUS:
                task.status = "queued"
                session.commit()
    except Exception:
        pass


def _recording_call(task_id: str, streamer) -> object:
    def call(prompt: str, model: str | None = None) -> str:
        parts: list[str] = []
        for chunk in streamer(prompt, model):
            parts.append(chunk)
            record_chunk(task_id, chunk)
        return "".join(parts)

    return call


def start_fast_task(session_factory: sessionmaker, session: Session, task: Task) -> bool:
    """Execute an ai_only task immediately; return False when it must fall
    back to the worker queue."""
    from . import worker as worker_mod
    from .executors import STREAM_EXECUTORS
    from .routing import model_for_executor
    from .tasks import get_settings, reserve_executor

    try:
        with session_factory() as reserve_session:
            executor = reserve_executor(
                reserve_session, task.id, task.recommended_executor
            )
            reserve_session.commit()
        if executor is None:
            _demote(session_factory, task.id)
            return False

        model = model_for_executor(
            executor, task.recommended_executor, task.recommended_model
        )
        streamer = STREAM_EXECUTORS.get(executor)
        call = _recording_call(task.id, streamer) if streamer else None
        stop = threading.Event()
        thread = threading.Thread(
            target=worker_mod.execute_reserved_task,
            args=(task.id, executor, task.prompt),
            kwargs={
                "model": model,
                "session_factory": session_factory,
                "on_done": stop.set,
                "call": call,
            },
            daemon=True,
        )
        heart = threading.Thread(
            target=worker_mod.heartbeat,
            args=(task.id, executor, stop),
            kwargs={
                "session_factory": session_factory,
                "interval": get_settings().heartbeat_seconds,
            },
            daemon=True,
        )
        thread.start()
        heart.start()
        return True
    except Exception:
        _demote(session_factory, task.id)
        return False
