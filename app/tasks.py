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

import ast
import os
from typing import Any
import random
from datetime import datetime, timezone
import threading
import time
import uuid

from sqlalchemy import and_, insert, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from .intent import classify_intent
from .memory import memory_prompt_block
from .allowlist import enabled_executors
from .config import get_settings
from .models import AppState, ExecutorLease, Message, ProviderCooldown, SandboxFile, SandboxJob, Task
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
                parent_task_id: str | None = None,
                sandbox: bool = False,
                detect_text: str | None = None,
                conversation_id: str | None = None,
                requested_provider: str | None = None,
                execution_mode: str | None = None,
                plan_id: str | None = None) -> Task:
    """Classify the request intent and persist a queued task. The sandbox is
    used only when the classifier decides the request needs a real execution;
    tool names, quoted commands, and code blocks never trigger it on their
    own. Per-message controls override the classifier: ai_only/explain_only
    force a normal AI answer, sandbox/validate force sandbox execution."""
    settings = get_settings()
    decision = classify_intent(prompt if detect_text is None else detect_text)
    if execution_mode in ("ai_only", "explain_only"):
        sandbox = False
    elif execution_mode in ("sandbox", "validate"):
        sandbox = True
    else:
        sandbox = bool(sandbox) or bool(decision["needs_sandbox"])
    memory_block = memory_prompt_block(session)
    if memory_block:
        prompt = f"{prompt}{memory_block}"
    if sandbox and SANDBOX_PROMPT_SUFFIX not in prompt and SANDBOX_REPO_PROMPT_SUFFIX not in prompt:
        prompt = f"{prompt}{SANDBOX_REPO_PROMPT_SUFFIX if github_repo else SANDBOX_PROMPT_SUFFIX}"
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
        conversation_id=conversation_id or None,
        sandbox=bool(sandbox),
        requested_provider=requested_provider or None,
        execution_mode=execution_mode or None,
        plan_id=plan_id or None,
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
    cancel_sandbox_jobs(session, task.id)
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
        ("custom", settings.enable_custom,
         True, bool(settings.custom_llm_base_url and settings.custom_llm_model)),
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

    task_row = session.get(Task, task_id)
    requested = getattr(task_row, "requested_provider", None) if task_row else None
    if requested:
        if requested in enabled_executors() and requested not in busy and requested not in cooldown:
            eligible = [requested]
        else:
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
            try:
                before_raw = _github_connector().read_file(repo, path, ref=branch)
            except Exception:
                before_raw = None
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
            try:
                from . import diffs as diff_service

                diff_service.github_file_diff(
                    session, task=task, path=path,
                    before=before_raw.encode("utf-8") if before_raw is not None else None,
                    after=(result or "").encode("utf-8") or None,
                )
            except Exception:
                pass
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
    """Queued tasks ready for dispatch. A task whose plan still awaits the
    owner's approval (or was rejected/cancelled) is never dispatched — no
    sandbox work starts before approval."""
    from .models import Plan
    from . import fastpath

    current = now()
    blocked_plans = select(Plan.task_id).where(
        Plan.status.in_(["draft", "awaiting_approval", "rejected", "cancelled"])
    )
    return list(session.scalars(
        select(Task).where(
            or_(
                Task.status.in_(["queued", "retry_wait"]),
                and_(
                    Task.status == fastpath.FAST_STATUS,
                    Task.created_at <= current - fastpath.FAST_STALE_SECONDS,
                ),
            ),
            (Task.next_attempt_at.is_(None)) | (Task.next_attempt_at <= current),
            Task.id.not_in(blocked_plans),
        ).order_by(Task.created_at).limit(limit)
    ))


# ---------- remote sandbox execution ----------

SANDBOX_PROMPT_SUFFIX = (
    "\n\nاكتب سكربت بايثون واحد فقط يحل المهمة، داخل كتلة كود واحدة بصيغة "
    "```python ... ```. لا تكتب أي شرح خارج كتلة الكود. السكربت يجب أن يطبع "
    "النتيجة بنفسه عبر print ولا يقرأ أو يعدّل ملفات خارج مجلده المؤقت. "
    "مهم: يبدأ السكربت في مجلد فارغ تمامًا؛ لا توجد فيه أي ملفات أو مشاريع أو أصول "
    "(لا assets ولا project.godot ولا ملفات .blend). على السكربت أن ينشئ كل ملف يحتاجه "
    "بنفسه (open(..., 'w') أو os.makedirs) قبل قراءته أو تشغيل godot/blender عليه، "
    "ولا يفترض وجود أي ملف آخر. "
    "الأمران `godot` (Godot 4.3 بدون واجهة، يضيف --headless تلقائيًا) و`blender` "
    "(Blender 4.2، استخدمه مع -b) مثبّتان في بيئة التنفيذ؛ إن احتاجت المهمة "
    "أحدهما فشغّله عبر subprocess (مثل subprocess.run(['godot', '--version']))."
)


def needs_sandbox(text: str) -> bool:
    """True when the intent classifier decides the request needs a real
    sandbox execution; tool names and quoted commands alone never trigger it."""
    return bool(classify_intent(text)["needs_sandbox"])


# Used instead of SANDBOX_PROMPT_SUFFIX when the task has a connected GitHub
# repo: the run starts inside a fresh checkout and changes are committed.
SANDBOX_REPO_PROMPT_SUFFIX = (
    "\n\nاكتب سكربت بايثون واحد فقط ينفّذ المهمة، داخل كتلة كود واحدة بصيغة "
    "```python ... ```. لا تكتب أي شرح خارج كتلة الكود. السكربت يبدأ داخل نسخة "
    "حديثة من المستودع المربوط (الفرع المختار فقط) والمجلد الحالي هو جذر المستودع، "
    "فعدّل الملفات مباشرة هناك (أنشئ الملفات الجديدة وعدّل أو احذف الموجودة). "
    "لا تشغّل أوامر git ولا تستخدم الشبكة لرفع الملفات: تُرفع كل التغييرات "
    "تلقائيًا في commit واحد إلى الفرع بعد نجاح السكربت، ثم تُحذف النسخة. "
    "اطبع بـ print ملخصًا لما غيّرته. الأمران `godot` (يضيف --headless تلقائيًا) "
    "و`blender` (استخدمه مع -b) مثبّتان؛ شغّلهما عبر subprocess عند الحاجة."
)


def _parses_as_python(code: str) -> bool:
    try:
        ast.parse(code)
    except (SyntaxError, ValueError):
        return False
    return True


def extract_script(result: str) -> str | None:
    """Return the script a sandbox task should run: the first fenced code
    block, or the whole result when it is bare, valid Python. Prose the model
    produced without a fence is rejected, never executed."""
    if not result or not result.strip():
        return None
    marker = "```"
    start = result.find(marker)
    if start == -1:
        stripped = result.strip()
        return stripped if _parses_as_python(stripped) else None
    body = result[start + len(marker):]
    newline = body.find("\n")
    if newline != -1 and body[:newline].strip().isalnum():
        body = body[newline + 1:]
    end = body.find(marker)
    if end != -1:
        body = body[:end]
    body = body.strip()
    return body or None


def create_sandbox_job(session: Session, task_id: str, script: str) -> SandboxJob:
    settings = get_settings()
    job = SandboxJob(
        id=str(uuid.uuid4()),
        task_id=task_id,
        script=script,
        status="queued",
        attempt_count=0,
        max_attempts=max(1, settings.max_attempts),
        created_at=now(),
    )
    session.add(job)
    session.flush()
    return job


def claim_sandbox_job(session: Session, worker_id: str) -> SandboxJob | None:
    """Lease one queued, due job to a remote worker (atomic under SQLite WAL
    via the single claim transaction; a claimed job is never handed out twice
    while its lease is alive)."""
    current = now()
    job = session.scalars(
        select(SandboxJob)
        .where(
            SandboxJob.status == "queued",
            (SandboxJob.next_attempt_at.is_(None)) | (SandboxJob.next_attempt_at <= current),
        )
        .order_by(SandboxJob.created_at)
        .limit(1)
    ).first()
    if job is None:
        return None
    settings = get_settings()
    job.status = "running"
    job.partial_output = None
    job.progress_seq = None
    try:
        from . import plans as plan_service

        plan_service.mark_plan_running(session, job.task_id)
    except Exception:
        pass
    job.worker_id = worker_id[:255] if worker_id else None
    job.lease_until = current + max(30, settings.sandbox_lease_seconds)
    job.attempt_count += 1
    job.updated_at = current
    session.flush()
    return job


def recover_sandbox_leases(session: Session) -> int:
    """Re-queue jobs whose worker died (lease expired) or fail them at the cap."""
    current = now()
    settings = get_settings()
    expired = list(session.scalars(
        select(SandboxJob).where(
            SandboxJob.status == "running",
            SandboxJob.lease_until.isnot(None),
            SandboxJob.lease_until < current,
        )
    ))
    recovered = 0
    for job in expired:
        if job.attempt_count < job.max_attempts:
            job.status = "queued"
            job.error = "انتهت صلاحية حجز بيئة التنفيذ؛ إعادة المحاولة."
            job.next_attempt_at = current + settings.retry_base_seconds
            recovered += 1
        else:
            _fail_sandbox_job_permanently(session, job, "انتهت صلاحية حجز بيئة التنفيذ نهائيًا.")
        job.updated_at = current
    if recovered or expired:
        session.flush()
    return recovered


def _fail_sandbox_job_permanently(session: Session, job: SandboxJob, error: str) -> None:
    job.status = "failed"
    job.error = redact_secrets(error)
    job.completed_at = now()
    task = session.get(Task, job.task_id)
    if task is not None and task.status == "sandbox_wait":
        task.status = "failed"
        task.error = f"فشل تنفيذ السكربت في بيئة التنفيذ: {redact_secrets(error)}"
        task.completed_at = now()
        session.execute(
            text("DELETE FROM executor_leases WHERE task_id = :task_id"),
            {"task_id": task.id},
        )
        try:
            from . import plans as plan_service

            plan_service.mark_plan_terminal(session, task.id, completed=False)
        except Exception:
            pass


FEEDBACK_MARKER = "\n\n=== نتيجة المحاولة السابقة ==="


def _retry_with_feedback(session: Session, job: SandboxJob, error: str) -> bool:
    """A script that ran and crashed goes back to the model together with its
    error, so the next script fixes the problem instead of repeating it.
    Returns False when the failure is not a script failure (infrastructure
    errors keep the plain re-queue) or the task is out of attempts."""
    if not (error or "").startswith("exit code"):
        return False
    task = session.get(Task, job.task_id)
    if task is None or task.status != "sandbox_wait":
        return False
    if task.attempt_count >= task.max_attempts:
        return False
    error = redact_secrets(error)[-1500:]
    previous = (job.script or "")[-3000:]
    base = (task.prompt or "").split(FEEDBACK_MARKER, 1)[0]
    task.prompt = (
        f"{base}{FEEDBACK_MARKER}\n"
        "السكربت التالي فشل عند تشغيله في بيئة التنفيذ. أصلح السبب واكتب سكربتًا "
        "جديدًا كاملًا (كتلة كود واحدة) ولا تكرر الخطأ نفسه. تذكّر أن المجلد يبدأ "
        "فارغًا وأن عليك إنشاء أي ملف تحتاجه.\n"
        f"السكربت السابق:\n```python\n{previous}\n```\nالخطأ:\n{error}\n"
    )
    job.status = "failed"
    job.error = error
    job.completed_at = now()
    task.status = "queued"
    task.next_attempt_at = None
    task.error = f"فشل السكربت؛ تُعاد كتابته تلقائيًا بعد إرسال الخطأ إلى النموذج ({task.attempt_count}/{task.max_attempts})."
    session.execute(
        text("DELETE FROM executor_leases WHERE task_id = :task_id"),
        {"task_id": task.id},
    )
    return True


def update_sandbox_progress(session: Session, job_id: str, output: str,
                            worker_id: str | None = None,
                            seq: int | None = None) -> SandboxJob | None:
    """Replace the job's live output tail while it runs (the bridge polls
    ai-sandbox and reports snapshots). Only active jobs accept progress.
    Duplicate or out-of-order sequence numbers are ignored without a write."""
    job = session.get(SandboxJob, job_id)
    if job is None or job.status not in ("queued", "running"):
        return None
    if seq is not None and job.progress_seq is not None and seq <= job.progress_seq:
        return job
    settings = get_settings()
    cap = max(1000, settings.sandbox_max_output_chars)
    job.partial_output = (output or "").strip()[-cap:] or None
    if seq is not None:
        job.progress_seq = seq
    job.worker_id = worker_id[:255] if worker_id else job.worker_id
    job.updated_at = now()
    session.flush()
    return job


SANDBOX_FILE_EXTS = (".py", ".gd", ".blend", ".png", ".jpg", ".jpeg",
                     ".zip", ".txt", ".md")

_FILE_KINDS = {
    ".py": "text/x-python", ".gd": "text/x-gdscript",
    ".blend": "application/x-blender", ".png": "image/png",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".zip": "application/zip", ".txt": "text/plain", ".md": "text/markdown",
}


def _file_kind(filename: str) -> str:
    return _FILE_KINDS.get(os.path.splitext(filename)[1].lower(),
                           "application/octet-stream")


def store_sandbox_file(session: Session, job_id: str, filename: str,
                       data: bytes) -> SandboxFile | None:
    """Persist one output file reported by the bridge after a successful run.
    Extension allowlist, size cap, and per-task dedupe (same-name files are
    replaced so bridge retries never duplicate). Internal paths are never
    stored — the bridge sends a bare filename."""
    job = session.get(SandboxJob, job_id)
    if job is None:
        return None
    filename = os.path.basename((filename or "").strip().replace("\\", "/"))
    ext = os.path.splitext(filename)[1].lower()
    if not filename or ext not in SANDBOX_FILE_EXTS:
        raise ValueError("امتداد الملف غير مسموح")
    settings = get_settings()
    if len(data) > settings.sandbox_max_file_bytes:
        raise ValueError("الملف أكبر من الحد المسموح")
    message_id = session.scalars(
        select(Message.id).where(Message.task_id == job.task_id).limit(1)
    ).first()
    existing = session.scalars(
        select(SandboxFile).where(
            SandboxFile.task_id == job.task_id,
            SandboxFile.filename == filename,
        ).limit(1)
    ).first()
    if existing is not None:
        session.delete(existing)
        session.flush()
    stored = SandboxFile(
        id=str(uuid.uuid4()),
        task_id=job.task_id,
        message_id=message_id,
        filename=filename,
        size=len(data),
        kind=_file_kind(filename),
        data=data,
        created_at=now(),
    )
    session.add(stored)
    session.flush()
    return stored


def _sandbox_files_dict(session: Session | None, task: Task) -> list[dict[str, Any]]:
    if session is None:
        return []
    files = session.scalars(
        select(SandboxFile).where(SandboxFile.task_id == task.id)
        .order_by(SandboxFile.created_at.asc())
    ).all()
    return [
        {"id": f.id, "filename": f.filename, "size": f.size, "kind": f.kind}
        for f in files
    ]


def complete_sandbox_job(session: Session, job_id: str, exit_code: int,
                         output: str | None, worker_id: str | None) -> SandboxJob | None:
    """Record the execution outcome; success appends the output to the task
    result and queues the normal Drive/GitHub saves."""
    settings = get_settings()
    job = session.get(SandboxJob, job_id)
    if job is None or job.status in ("completed", "failed", "cancelled"):
        return job
    cap = max(1000, settings.sandbox_max_output_chars)
    output = (output or "")[:cap]
    job.exit_code = exit_code
    job.worker_id = worker_id[:255] if worker_id else job.worker_id
    job.updated_at = now()
    if exit_code == 0:
        job.status = "completed"
        job.output = output
        job.error = None
        job.completed_at = job.updated_at
        task = session.get(Task, job.task_id)
        if task is not None and task.status == "sandbox_wait":
            script = task.result or ""
            combined = script.rstrip()
            if output.strip():
                combined = f"{combined}\n\n--- نتيجة التنفيذ في بيئة التنفيذ ---\n{output.rstrip()}"
            task.status = "completed"
            task.result = combined
            task.error = None
            task.completed_at = job.updated_at
            current = job.updated_at
            task.drive_status = "pending"
            task.drive_next_attempt_at = current
            if task.github_repo and task.github_write_path:
                task.github_status = "pending"
                task.github_next_attempt_at = current
            try:
                from . import plans as plan_service

                plan_service.mark_plan_terminal(session, task.id, completed=True)
            except Exception:
                pass
        session.flush()
        return job
    if job.attempt_count < job.max_attempts:
        job.status = "queued"
        job.output = output
        job.error = f"خرج السكربت بالرمز {exit_code}؛ إعادة المحاولة."
        job.next_attempt_at = now() + min(
            30.0 * (2 ** max(0, job.attempt_count - 1)), 3600.0
        )
    else:
        job.output = output
        _fail_sandbox_job_permanently(session, job, f"خرج السكربت بالرمز {exit_code}")
    session.flush()
    return job


def fail_sandbox_job(session: Session, job_id: str, error: str,
                     worker_id: str | None) -> SandboxJob | None:
    job = session.get(SandboxJob, job_id)
    if job is None or job.status in ("completed", "failed", "cancelled"):
        return job
    job.worker_id = worker_id[:255] if worker_id else job.worker_id
    job.updated_at = now()
    if _retry_with_feedback(session, job, error):
        session.flush()
        return job
    if job.attempt_count < job.max_attempts:
        job.status = "queued"
        job.error = redact_secrets(error)[:2000]
        job.next_attempt_at = now() + min(
            30.0 * (2 ** max(0, job.attempt_count - 1)), 3600.0
        )
    else:
        _fail_sandbox_job_permanently(session, job, error)
    session.flush()
    return job


def cancel_sandbox_jobs(session: Session, task_id: str) -> int:
    """Cancel pending jobs of a cancelled task; running ones are left to their
    lease expiry so a live worker is never interrupted mid-run."""
    jobs = list(session.scalars(
        select(SandboxJob).where(
            SandboxJob.task_id == task_id,
            SandboxJob.status == "queued",
        )
    ))
    for job in jobs:
        job.status = "cancelled"
        job.completed_at = now()
    if jobs:
        session.flush()
    return len(jobs)


# ---------- serialization (shared with the chat threads API) ----------

def _iso(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def _sandbox_job_dict(session: Session | None, task: Task) -> dict[str, Any] | None:
    """Latest sandbox execution of the task (script, status, output)."""
    if not task.sandbox or session is None:
        return None
    job = session.scalars(
        select(SandboxJob).where(SandboxJob.task_id == task.id)
        .order_by(SandboxJob.created_at.desc()).limit(1)
    ).first()
    if job is None:
        return None
    return {
        "id": job.id, "status": job.status, "script": job.script,
        "output": job.output, "error": job.error, "exit_code": job.exit_code,
        "partial_output": job.partial_output,
        "attempt_count": job.attempt_count, "max_attempts": job.max_attempts,
        "worker_id": job.worker_id,
    }


def _sandbox_attempts(session: Session | None, task: Task) -> list[dict[str, Any]]:
    """Every sandbox execution attempt of the task, oldest first. Failed
    attempts stay here for debugging even after the retry loop moves on."""
    if not task.sandbox or session is None:
        return []
    jobs = session.scalars(
        select(SandboxJob).where(SandboxJob.task_id == task.id)
        .order_by(SandboxJob.created_at.asc())
    ).all()
    return [
        {
            "id": job.id, "status": job.status,
            "script_tail": (job.script or "")[-400:],
            "error": job.error, "exit_code": job.exit_code,
            "attempt_count": job.attempt_count,
            "created_at": _iso(job.created_at),
            "completed_at": _iso(job.completed_at),
        }
        for job in jobs
    ]


def serialize_task(session: Session, task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "prompt": task.prompt,
        "status": task.status,
        "executor": task.executor,
        "recommended_executor": task.recommended_executor,
        "recommended_model": task.recommended_model,
        "result": task.result,
        "error": task.error,
        "created_at": _iso(task.created_at),
        "updated_at": _iso(task.updated_at),
        "started_at": _iso(task.started_at),
        "completed_at": _iso(task.completed_at),
        "attempt_count": task.attempt_count,
        "max_attempts": task.max_attempts,
        "next_attempt_at": _iso(task.next_attempt_at),
        "drive_file_id": task.drive_file_id,
        "drive_link": task.drive_link,
        "drive_status": task.drive_status,
        "drive_error": task.drive_error,
        "drive_artifacts": list(task.drive_artifacts or []),
        "github_repo": task.github_repo,
        "github_branch": task.github_branch,
        "github_read_paths": list(task.github_read_paths or []),
        "github_write_path": task.github_write_path,
        "github_status": task.github_status,
        "github_link": task.github_link,
        "github_error": task.github_error,
        "parent_task_id": task.parent_task_id,
        "conversation_id": task.conversation_id,
        "sandbox": bool(task.sandbox),
        "requested_provider": task.requested_provider,
        "execution_mode": task.execution_mode,
        "plan_id": task.plan_id,
        "recovery_state": task.recovery_state,
        "sandbox_job": _sandbox_job_dict(session, task),
        "sandbox_attempts": _sandbox_attempts(session, task),
        "sandbox_files": _sandbox_files_dict(session, task),
    }
