"""Recovery for interrupted sandbox executions.

Classifies a task's sandbox state (completed / failed / cancelled /
interrupted_unknown / resumable / not_resumable) and requeues work without
ever duplicating a result: the resume request carries an idempotency key,
and a newer successful result is never overwritten by an older retry.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import SandboxJob, Task
from .tasks import now

RESUME_STATUSES = {"failed", "cancelled", "interrupted_unknown"}


def classify(task: Task, job: SandboxJob | None) -> str:
    if task.status == "completed":
        return "completed"
    if task.status == "cancelled":
        return "cancelled"
    if job is None:
        return "not_resumable" if task.status == "failed" else "interrupted_unknown"
    if job.status == "completed":
        return "completed"
    if job.status == "failed":
        if job.attempt_count < job.max_attempts:
            return "resumable"
        return "failed"
    if job.status == "cancelled":
        return "resumable"
    if job.status in ("queued", "claimed", "running", "sandbox_wait"):
        return "interrupted_unknown"
    return "not_resumable"


def latest_job(session: Session, task_id: str) -> SandboxJob | None:
    return session.scalars(
        select(SandboxJob).where(SandboxJob.task_id == task_id)
        .order_by(SandboxJob.created_at.desc()).limit(1)
    ).first()


def status(session: Session, task_id: str) -> dict[str, Any] | None:
    task = session.get(Task, task_id)
    if task is None:
        return None
    job = latest_job(session, task_id)
    state = classify(task, job)
    return {
        "task_id": task_id,
        "state": state,
        "task_status": task.status,
        "job_id": job.id if job else None,
        "job_status": job.status if job else None,
        "attempt_count": job.attempt_count if job else task.attempt_count,
        "max_attempts": job.max_attempts if job else task.max_attempts,
        "recovery_request_id": task.recovery_request_id,
        "sandbox": bool(task.sandbox),
        "can_resume": state in ("resumable", "interrupted_unknown") and bool(task.sandbox),
        "can_restart": state in ("failed", "cancelled", "resumable",
                                 "interrupted_unknown") and bool(task.sandbox),
        "github_link": task.github_link,
        "result_ready": task.status == "completed" and bool(task.result),
    }


def resume(session: Session, task_id: str, *, request_id: str | None = None,
           mode: str = "resume") -> dict[str, Any]:
    """Requeue the latest sandbox job of an interrupted task.

    Idempotent: the same request_id returns the existing outcome instead of
    starting a second execution. A completed task is never re-run, so no
    duplicate result can appear."""
    task = session.get(Task, task_id)
    if task is None:
        raise LookupError("المهمة غير موجودة")
    if not task.sandbox:
        raise ValueError("هذه المهمة ليست مهمة sandbox")
    request_id = (request_id or str(uuid.uuid4()))[:80]
    if task.recovery_request_id == request_id and task.recovery_state == mode:
        return {"task_id": task_id, "request_id": request_id,
                "recovery_state": task.recovery_state, "already_done": True}
    if task.status == "completed":
        return {"task_id": task_id, "request_id": request_id,
                "recovery_state": "completed", "already_done": True}
    job = latest_job(session, task_id)
    if job is None:
        raise ValueError("لا يوجد تنفيذ sandbox لهذه المهمة")
    if job.status in ("claimed", "running"):
        raise ValueError("التنفيذ لا يزال قيد التشغيل لدى العامل")
    job.status = "queued"
    job.attempt_count = job.attempt_count + 1
    job.lease_until = None
    job.worker_id = None
    job.next_attempt_at = None
    job.partial_output = None
    task.status = "sandbox_wait"
    task.recovery_state = mode
    task.recovery_request_id = request_id
    session.flush()
    return {"task_id": task_id, "job_id": job.id, "request_id": request_id,
            "recovery_state": mode, "already_done": False}
