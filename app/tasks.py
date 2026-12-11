"""Task lifecycle: creation, executor reservation, retries, Drive upload retry.

All functions take an explicit session or session factory so both the API, the
worker, and the tests can inject their own database.

Executor rules (applied to the executor pool only, never to the OpenRouter
coordinator call):
- one active task per executor (busy lock, released on completion or failure);
- no same executor for consecutive tasks when another executor is available;
- expired leases are recovered, so worker restarts never duplicate execution.
"""
from __future__ import annotations

import random
import threading
import time
import uuid

from sqlalchemy import insert, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from .allowlist import enabled_executors
from .config import get_settings
from .models import AppState, ExecutorLease, ProviderCooldown, Task
from .redaction import redact_secrets
from .routing import recommend_executor

DRIVE_UPLOAD_LOCK = threading.Lock()
GITHUB_UPLOAD_LOCK = threading.Lock()

LAST_EXECUTOR_KEY = "last_executor"
EXECUTOR_CURSOR_KEY = "executor_cursor"


def now() -> float:
    return time.time()


def create_task(session: Session, prompt: str, discord_user_id: str | None = None,
                github_repo: str | None = None,
                github_branch: str | None = None,
                github_read_paths: list[str] | None = None,
                github_write_path: str | None = None,
                parent_task_id: str | None = None) -> Task:
    """Classify once via the coordinator and persist a queued task."""
    settings = get_settings()
    task_id = str(uuid.uuid4())
    decision = recommend_executor(task_id, prompt)
    task = Task(
        id=task_id,
        prompt=prompt,
        status="queued",
        recommended_executor=decision.provider,
        recommended_model=decision.model,
        created_at=now(),
        max_attempts=max(1, settings.max_attempts),
        drive_status="not_ready",
        drive_artifacts=[],
        discord_user_id=discord_user_id,
        github_repo=github_repo or None,
        github_branch=github_branch or None,
        github_read_paths=list(github_read_paths or []),
        github_write_path=github_write_path or None,
        github_status="not_ready",
        github_attempt_count=0,
        parent_task_id=parent_task_id or None,
    )
    session.add(task)
    session.flush()
    return task


def list_tasks(session: Session, limit: int = 100, status: str | None = None,
               discord_user_id: str | None = None) -> list[Task]:
    statement = select(Task).order_by(Task.created_at.desc()).limit(max(1, min(limit, 500)))
    if status:
        statement = statement.where(Task.status == status)
    if discord_user_id:
        statement = statement.where(Task.discord_user_id == discord_user_id)
    return list(session.scalars(statement))


def get_task(session: Session, task_id: str) -> Task | None:
    return session.get(Task, task_id)


def get_task_for_discord_user(session: Session, task_id: str,
                              discord_user_id: str | None) -> Task | None:
    """Return the task only when it belongs to this Discord user.

    A user must never read, cancel, or retrieve another user's tasks; tasks
    submitted through the web (discord_user_id NULL) are not visible here.
    """
    if not discord_user_id:
        return None
    task = session.get(Task, task_id)
    if task is None or task.discord_user_id != discord_user_id:
        return None
    return task


def cancel_task(session: Session, task_id: str,
                discord_user_id: str | None = None) -> Task | None:
    """Cancel a task if its current state permits cancellation.

    discord_user_id=None (web) may cancel any task; a Discord caller may only
    cancel tasks they submitted themselves. Returns the updated task, or None
    when the task does not exist or is not owned by the caller.
    Raises ValueError when the task exists but cannot be cancelled.
    """
    if discord_user_id is not None:
        task = get_task_for_discord_user(session, task_id, discord_user_id)
    else:
        task = session.get(Task, task_id)
    if task is None:
        return None
    if task.status in ("completed", "failed"):
        raise ValueError("terminal")
    if task.status == "running":
        raise ValueError("running")
    task.status = "failed"
    task.error = "أُلغيت المهمة بواسطة المستخدم"
    task.next_attempt_at = None
    task.completed_at = now()
    task.updated_at = task.completed_at
    session.execute(
        text("DELETE FROM executor_leases WHERE task_id = :task_id"),
        {"task_id": task_id},
    )
    session.flush()
    return task


def recover_expired_leases(session: Session) -> int:
    """Return abandoned running tasks to retry_wait, or fail them at the cap."""
    current = now()
    settings = get_settings()
    expired = session.execute(
        select(ExecutorLease, Task)
        .join(Task, Task.id == ExecutorLease.task_id)
        .where(ExecutorLease.lease_until < current)
    ).all()
    recovered = 0
    for lease, task in expired:
        if task.attempt_count < task.max_attempts:
            task.status = "retry_wait"
            task.executor = None
            task.error = "Worker lease expired; retrying."
            task.next_attempt_at = current + settings.retry_base_seconds
        else:
            task.status = "failed"
            task.executor = None
            task.error = "Worker lease expired; maximum attempts reached."
            task.next_attempt_at = None
        task.updated_at = current
        session.delete(lease)
        recovered += 1
    return recovered


def _rotate(executors: list[str], cursor: int) -> list[str]:
    return executors[cursor % len(executors):] + executors[:cursor % len(executors)]


def _insert_state_ignored(session: Session, key: str, value: str) -> None:
    """Insert a state row if absent, safely under concurrent reservations.

    Uses ON CONFLICT DO NOTHING (PostgreSQL) / INSERT OR IGNORE semantics
    (SQLite) so two reservation threads initializing the same row cannot
    crash each other with a UNIQUE-constraint error.
    """
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        stmt = pg_insert(AppState).values(key=key, value=value).on_conflict_do_nothing(
            index_elements=[AppState.key]
        )
    elif dialect == "sqlite":
        stmt = sqlite_insert(AppState).values(key=key, value=value).on_conflict_do_nothing(
            index_elements=[AppState.key]
        )
    else:
        stmt = insert(AppState).values(key=key, value=value)
    session.execute(stmt)


def ensure_state_rows(session: Session) -> None:
    """Guarantee the rotation-state rows exist (safe to call concurrently)."""
    _insert_state_ignored(session, LAST_EXECUTOR_KEY, "")
    _insert_state_ignored(session, EXECUTOR_CURSOR_KEY, "0")


def active_cooldowns(session: Session) -> dict[str, float]:
    """Executors currently in quota cooldown, with their expiry timestamps."""
    current = now()
    rows = session.execute(
        select(ProviderCooldown.executor, ProviderCooldown.until).where(
            ProviderCooldown.until > current
        )
    ).all()
    return {executor: until for executor, until in rows}


def provider_status(session: Session) -> dict:
    """Non-sensitive worker status for the workshop team panel: enabled,
    configured (credential present), busy (active lease), or in cooldown.
    Never exposes credentials or model strings."""
    settings = get_settings()
    current = now()
    busy = {
        row[0]
        for row in session.execute(
            select(ExecutorLease.executor).where(ExecutorLease.lease_until > current)
        )
    }
    cooldowns = active_cooldowns(session)
    specs = [
        ("gemini", settings.enable_gemini,
         bool(settings.gemini_api_key), bool(settings.gemini_model)),
        ("cloudflare", settings.enable_cloudflare,
         bool(settings.cloudflare_api_token and settings.cloudflare_account_id),
         bool(settings.cloudflare_model)),
        ("openrouter", settings.enable_openrouter,
         bool(settings.openrouter_api_key), bool(settings.openrouter_model)),
    ]
    workers = []
    for name, enabled, configured, model_set in specs:
        if not enabled:
            state = "disabled"
        elif name in busy:
            state = "busy"
        elif name in cooldowns:
            state = "cooldown"
        elif configured:
            state = "ready"
        else:
            state = "unconfigured"
        workers.append({"id": name, "state": state, "model_set": model_set})
    return {
        "coordinator_configured": bool(settings.cohere_api_key),
        "workers": workers,
    }


def reserve_executor(session: Session, task_id: str, recommended: str | None) -> str | None:
    """Atomically enforce one active task per executor and no adjacent repeats.

    Skips executors with an active reservation (busy lock) or an active quota
    cooldown, so a rate-limited provider is never retried aggressively and
    another eligible executor is preferred.

    Returns the reserved executor, or None when every executor is unavailable
    or the rotation rule leaves no eligible one (the task stays queued).
    """
    settings = get_settings()
    executors = enabled_executors()
    current = now()

    # Serialize concurrent reservations: row lock on PostgreSQL, transaction
    # serialization on SQLite.
    session.execute(
        select(AppState.value).where(AppState.key == LAST_EXECUTOR_KEY).with_for_update()
    )
    ensure_state_rows(session)
    last = session.get(AppState, LAST_EXECUTOR_KEY)
    cursor_row = session.get(AppState, EXECUTOR_CURSOR_KEY)
    if last is None or cursor_row is None:
        raise RuntimeError("Rotation state rows are missing after initialization.")

    busy = {
        row[0]
        for row in session.execute(
            select(ExecutorLease.executor).where(ExecutorLease.lease_until > current)
        )
    }
    cooldown = set(active_cooldowns(session))
    rotated = _rotate(executors, int(cursor_row.value or "0"))
    eligible = [
        name
        for name in rotated
        if name not in busy and name not in cooldown and name != last.value
    ]

    if not eligible:
        return None

    executor = recommended if recommended in eligible else eligible[0]
    session.add(ExecutorLease(executor=executor, task_id=task_id, lease_until=current + settings.lease_seconds))
    last.value = executor
    cursor_row.value = str((executors.index(executor) + 1) % len(executors))

    task = session.get(Task, task_id)
    if task is None:
        raise RuntimeError(f"Unknown task: {task_id}")
    task.status = "running"
    task.executor = executor
    task.error = None
    task.next_attempt_at = None
    task.started_at = current
    task.attempt_count += 1
    task.updated_at = current
    session.flush()
    return executor


def retry_delay(attempt_count: int, retry_after: float | None = None) -> float:
    """Exponential backoff with jitter, honoring provider Retry-After."""
    settings = get_settings()
    exponential = min(
        settings.retry_base_seconds * (2 ** max(0, attempt_count - 1)),
        settings.retry_max_seconds,
    )
    jittered = exponential * random.uniform(0.8, 1.2)
    return max(jittered, retry_after or 0.0)


def finish_task(session: Session, task_id: str, executor: str, result: str | None,
                error: str | None, retryable: bool = False,
                retry_after: float | None = None,
                quota: bool = False) -> tuple[str, float | None]:
    """Record the outcome, release the busy lock, and schedule retries.

    A quota/rate-limit error puts the provider in cooldown and waits out the
    cooldown before retrying, so quota errors are never retried aggressively.

    Terminal states (completed, failed) are final: a stale or cancelled run
    only releases its reservation and never overwrites them.
    """
    task = session.get(Task, task_id)
    if task is None:
        raise RuntimeError(f"Unknown task: {task_id}")
    current = now()
    delay: float | None = None
    settings = get_settings()
    error = redact_secrets(error) if error else error

    if task.status in ("completed", "failed"):
        session.execute(
            text("DELETE FROM executor_leases WHERE task_id = :task_id AND executor = :executor"),
            {"task_id": task_id, "executor": executor},
        )
        session.flush()
        return task.status, None

    if error is None:
        task.status = "completed"
        task.result = result
        task.error = None
        task.next_attempt_at = None
        task.completed_at = current
        task.drive_status = "pending"
        task.drive_error = None
        task.drive_next_attempt_at = current
        if task.github_repo and task.github_write_path:
            task.github_status = "pending"
            task.github_error = None
            task.github_next_attempt_at = current
    elif retryable and task.attempt_count < task.max_attempts:
        task.status = "retry_wait"
        task.error = error
        delay = retry_delay(task.attempt_count, retry_after)
        if quota:
            delay = max(delay, settings.quota_cooldown_seconds, retry_after or 0.0)
            session.merge(
                ProviderCooldown(executor=executor, until=current + settings.quota_cooldown_seconds)
            )
        task.next_attempt_at = current + delay
    else:
        task.status = "failed"
        task.error = error
        task.next_attempt_at = None
        task.completed_at = current
        if quota:
            session.merge(
                ProviderCooldown(executor=executor, until=current + settings.quota_cooldown_seconds)
            )

    task.updated_at = current
    session.execute(
        text("DELETE FROM executor_leases WHERE task_id = :task_id AND executor = :executor"),
        {"task_id": task_id, "executor": executor},
    )
    session.flush()
    return task.status, delay


def _drive_store():
    from .drive import DriveStore

    return DriveStore()


def save_pending_drive_output(task_id: str, factory: sessionmaker | None = None) -> None:
    """Save a completed text result to Drive.

    A failed upload retries storage only; it never reruns the model task.
    """
    factory = factory or get_session_factory_any()
    with DRIVE_UPLOAD_LOCK:
        with factory() as session:
            task = session.get(Task, task_id)
            if task is None or task.status != "completed" or task.drive_status != "pending":
                return
            if task.drive_next_attempt_at and task.drive_next_attempt_at > now():
                return
            prompt, result = task.prompt, task.result or ""

        try:
            file_info = _drive_store().save_result(task_id, prompt, result)
        except Exception as exc:
            with factory() as session:
                task = session.get(Task, task_id)
                if task is None:
                    return
                attempt = task.drive_attempt_count + 1
                delay = min(
                    30.0 * (2 ** max(0, attempt - 1)), 3600.0
                )
                task.drive_status = "pending"
                task.drive_error = str(exc)
                task.drive_attempt_count = attempt
                task.drive_next_attempt_at = now() + delay
                session.commit()
            return

        with factory() as session:
            task = session.get(Task, task_id)
            if task is None:
                return
            task.drive_file_id = file_info["id"]
            task.drive_link = file_info.get("webViewLink", "")
            task.drive_status = "saved"
            task.drive_error = None
            task.drive_next_attempt_at = None
            task.drive_attempt_count += 1
            session.commit()


def process_pending_drive_uploads(factory: sessionmaker | None = None, limit: int = 20) -> None:
    factory = factory or get_session_factory_any()
    current = now()
    with factory() as session:
        ids = list(session.scalars(
            select(Task.id).where(
                Task.status == "completed",
                Task.drive_status == "pending",
                (Task.drive_next_attempt_at.is_(None)) | (Task.drive_next_attempt_at <= current),
            ).order_by(Task.created_at).limit(limit)
        ))
    for task_id in ids:
        save_pending_drive_output(task_id, factory)


def _github_connector():
    from . import github_connector

    return github_connector


def save_pending_github_output(task_id: str, factory: sessionmaker | None = None) -> None:
    """Push a completed result to the task's GitHub repository path.

    A failed push retries the connector only; it never reruns the model task.
    """
    factory = factory or get_session_factory_any()
    with GITHUB_UPLOAD_LOCK:
        with factory() as session:
            task = session.get(Task, task_id)
            if task is None or task.status != "completed" or task.github_status != "pending":
                return
            if not (task.github_repo and task.github_write_path):
                return
            if task.github_next_attempt_at and task.github_next_attempt_at > now():
                return
            repo, path, result = task.github_repo, task.github_write_path, task.result or ""
            branch = task.github_branch or None
            message = f"workshop: نتيجة المهمة {task_id}"

        try:
            info = _github_connector().write_file(
                repo, path, result, message, branch=branch
            )
        except Exception as exc:
            with factory() as session:
                task = session.get(Task, task_id)
                if task is None:
                    return
                attempt = task.github_attempt_count + 1
                delay = min(30.0 * (2 ** max(0, attempt - 1)), 3600.0)
                task.github_status = "pending"
                task.github_error = str(exc)
                task.github_attempt_count = attempt
                task.github_next_attempt_at = now() + delay
                session.commit()
            return

        with factory() as session:
            task = session.get(Task, task_id)
            if task is None:
                return
            task.github_status = "saved"
            task.github_link = info.get("html_url", "")
            task.github_error = None
            task.github_next_attempt_at = None
            task.github_attempt_count += 1
            session.commit()


def process_pending_github_uploads(factory: sessionmaker | None = None, limit: int = 20) -> None:
    factory = factory or get_session_factory_any()
    current = now()
    with factory() as session:
        ids = list(session.scalars(
            select(Task.id).where(
                Task.status == "completed",
                Task.github_status == "pending",
                Task.github_repo.is_not(None),
                Task.github_write_path.is_not(None),
                (Task.github_next_attempt_at.is_(None)) | (Task.github_next_attempt_at <= current),
            ).order_by(Task.created_at).limit(limit)
        ))
    for task_id in ids:
        save_pending_github_output(task_id, factory)


def get_session_factory_any() -> sessionmaker:
    from .db import get_session_factory

    return get_session_factory()


def upload_task_artifact(task_id: str, local_path: str,
                         factory: sessionmaker | None = None) -> dict[str, str]:
    """Upload a local output file produced by a task/tool and record its link."""
    factory = factory or get_session_factory_any()
    with factory() as session:
        if session.get(Task, task_id) is None:
            raise RuntimeError(f"Unknown task: {task_id}")
    with DRIVE_UPLOAD_LOCK:
        file_info = _drive_store().upload_artifact(task_id, local_path)
        with factory() as session:
            task = session.get(Task, task_id)
            if task is None:
                raise RuntimeError(f"Unknown task: {task_id}")
            artifacts = list(task.drive_artifacts or [])
            if not any(item.get("id") == file_info["id"] for item in artifacts):
                artifacts.append(file_info)
            task.drive_artifacts = artifacts
            session.commit()
        return file_info


def waiting_tasks(session: Session, limit: int = 100) -> list[Task]:
    current = now()
    return list(session.scalars(
        select(Task).where(
            Task.status.in_(["queued", "retry_wait"]),
            (Task.next_attempt_at.is_(None)) | (Task.next_attempt_at <= current),
        ).order_by(Task.created_at).limit(limit)
    ))
