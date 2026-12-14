"""Background worker process.

Run separately from the web server:

    python -m app.worker

The worker picks up queued tasks and due retries, reserves an executor, runs
the model call, and retries Drive uploads independently of model execution.
"""
from __future__ import annotations

import signal
import sys
import threading
from typing import Callable

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from .allowlist import configured_model_problems
from .models import Task
from .config import Settings, get_settings
from .db import get_session_factory
from .executors import EXECUTE
from .http_client import ProviderError
from .routing import model_for_executor
from .tasks import (
    create_sandbox_job,
    extract_script,
    finish_task,
    process_pending_drive_uploads,
    process_pending_github_uploads,
    recover_expired_leases,
    recover_sandbox_leases,
    reserve_executor,
    save_pending_drive_output,
    save_pending_github_output,
    waiting_tasks,
)


def execute_reserved_task(task_id: str, executor: str, prompt: str, *,
                          model: str | None = None,
                          session_factory: sessionmaker,
                          on_done: Callable[[], None] | None = None,
                          call: Callable[[str], str] | None = None) -> None:
    try:
        result = (call or EXECUTE[executor])(prompt, model)
        with session_factory() as session:
            task = session.get(Task, task_id)
            if task is not None and task.sandbox:
                script = extract_script(result)
                if script is None:
                    status, _ = finish_task(
                        session, task_id, executor, None,
                        "لم ينتج النموذج سكربتًا قابلاً للتنفيذ.",
                        retryable=True,
                    )
                    session.commit()
                    if status == "retry_wait":
                        print(f"workshop: task {task_id} retry: no script produced", file=sys.stderr)
                    return
                create_sandbox_job(session, task_id, script)
                task.result = script
                task.status = "sandbox_wait"
                session.execute(
                    text("DELETE FROM executor_leases WHERE task_id = :task_id"),
                    {"task_id": task_id},
                )
                session.commit()
                print(f"workshop: task {task_id} script queued for sandbox execution", file=sys.stderr)
                return
            status, _ = finish_task(session, task_id, executor, result, None)
            session.commit()
        if status == "completed":
            save_pending_drive_output(task_id, session_factory)
            save_pending_github_output(task_id, session_factory)
    except Exception as exc:
        retryable = isinstance(exc, ProviderError) and exc.retryable
        retry_after = exc.retry_after if isinstance(exc, ProviderError) else None
        quota = isinstance(exc, ProviderError) and exc.quota
        with session_factory() as session:
            status, delay = finish_task(session, task_id, executor, None, str(exc),
                                        retryable=retryable, retry_after=retry_after,
                                        quota=quota)
            session.commit()
        if status == "retry_wait":
            print(f"workshop: task {task_id} retry in {delay:.1f}s after {executor} error", file=sys.stderr)
        else:
            print(f"workshop: task {task_id} failed permanently via {executor}", file=sys.stderr)
    finally:
        if on_done is not None:
            on_done()


def heartbeat(task_id: str, executor: str, stop: threading.Event, *,
              session_factory: sessionmaker, interval: float) -> None:
    from .models import ExecutorLease
    import time

    while not stop.wait(interval):
        try:
            with session_factory() as session:
                lease = session.get(ExecutorLease, executor)
                if lease is not None and lease.task_id == task_id:
                    lease.lease_until = time.time() + get_settings().lease_seconds
                    session.commit()
        except Exception as exc:
            print(f"workshop: heartbeat error: {exc}", file=sys.stderr)


def run_dispatch_cycle(session_factory: sessionmaker, active: dict[str, threading.Thread],
                       active_lock: threading.Lock) -> int:
    """One worker pass: lease recovery, Drive retries, task dispatch."""
    settings = get_settings()
    started = 0

    with session_factory() as session:
        recover_expired_leases(session)
        recover_sandbox_leases(session)
        session.commit()

    process_pending_drive_uploads(session_factory)
    process_pending_github_uploads(session_factory)

    # Async media generation: poll provider jobs for active MediaJobs.
    try:
        from .media.recovery import recover_media_jobs
        from .media.video import poll_active_media_jobs

        with session_factory() as session:
            recover_media_jobs(session)
            session.commit()
        poll_active_media_jobs(session_factory)
    except Exception as exc:
        print(f"workshop: media poll error: {exc}", file=sys.stderr)

    with active_lock:
        for task_id in [key for key, thread in active.items() if not thread.is_alive()]:
            active.pop(task_id, None)

    with session_factory() as session:
        pending = waiting_tasks(session)
    for task in pending:
        with active_lock:
            if len(active) >= max(1, settings.max_active_tasks):
                break
        with session_factory() as session:
            executor = reserve_executor(session, task.id, task.recommended_executor)
            session.commit()
        if executor is None:
            continue
        model = model_for_executor(executor, task.recommended_executor,
                                   task.recommended_model)
        stop = threading.Event()
        thread = threading.Thread(
            target=execute_reserved_task,
            args=(task.id, executor, task.prompt),
            kwargs={"model": model,
                    "session_factory": session_factory, "on_done": stop.set},
            daemon=True,
        )
        heart = threading.Thread(
            target=heartbeat,
            args=(task.id, executor, stop),
            kwargs={"session_factory": session_factory, "interval": settings.heartbeat_seconds},
            daemon=True,
        )
        with active_lock:
            active[task.id] = thread
        thread.start()
        heart.start()
        started += 1
    return started


def bootstrap_worker(settings: Settings | None = None) -> list[str]:
    """Register configured media providers in this process.

    The worker polls MediaJobs against the provider registry; without this
    every async media job fails with provider_missing after submission.
    """
    from .media.bootstrap import register_configured_providers

    return register_configured_providers(settings or get_settings())


def run_worker_loop(session_factory: sessionmaker | None = None) -> None:
    session_factory = session_factory or get_session_factory()
    settings = get_settings()
    for name in bootstrap_worker(settings):
        print(f"workshop worker: media provider enabled: {name}")
    active: dict[str, threading.Thread] = {}
    active_lock = threading.Lock()
    stop_event = threading.Event()

    def handle_signal(signum, frame):
        stop_event.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)
    for problem in configured_model_problems(settings):
        print(f"workshop: configuration problem: {problem}", file=sys.stderr)
    print(
        f"workshop worker started: poll={settings.poll_seconds}s "
        f"max_attempts={settings.max_attempts}"
    )
    while not stop_event.is_set():
        try:
            run_dispatch_cycle(session_factory, active, active_lock)
        except Exception as exc:
            print(f"workshop: dispatch cycle error: {exc}", file=sys.stderr)
        stop_event.wait(settings.poll_seconds)


if __name__ == "__main__":
    run_worker_loop()
