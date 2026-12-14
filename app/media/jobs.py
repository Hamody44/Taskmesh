"""MediaJob lifecycle: idempotent creation and safe status transitions.

MediaJobs track asynchronous provider generation independently from
SandboxJobs. Only artifact references and metadata are stored — binary media
data never enters the database. The unique index on `idempotency_key` makes
double-clicks, HTTP retries, worker retries, and reconnects safe.
"""
from __future__ import annotations

import time
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..memory import contains_secret
from ..models import MediaJob
from .errors import InvalidMediaRequestError
from .models import MEDIA_JOB_STATUSES, MediaRequest


def now() -> float:
    return time.time()


def get_media_job(session: Session, job_id: str) -> MediaJob | None:
    return session.get(MediaJob, job_id)


def find_by_idempotency_key(session: Session, idempotency_key: str) -> MediaJob | None:
    if not idempotency_key:
        return None
    return session.scalars(
        select(MediaJob).where(MediaJob.idempotency_key == idempotency_key)
    ).first()


def create_media_job(session: Session, request: MediaRequest, *,
                     conversation_id: str | None = None,
                     message_id: str | None = None,
                     task_id: str | None = None,
                     idempotency_key: str | None = None) -> tuple[MediaJob, bool]:
    """Create a MediaJob from a validated request, idempotently.

    Returns (job, created). A repeated call with the same idempotency key —
    from a double-click, HTTP retry, worker retry, or reconnect — returns the
    existing job instead of submitting a duplicate provider request.
    """
    existing = find_by_idempotency_key(session, idempotency_key or "")
    if existing is not None:
        return existing, False
    job = MediaJob(
        id=str(uuid.uuid4()),
        conversation_id=conversation_id,
        message_id=message_id,
        task_id=task_id,
        media_type=request.media_type,
        operation=request.operation,
        provider=None,
        model=request.model,
        provider_job_id=None,
        status="created",
        prompt=request.prompt,
        input_artifact_id=request.input_artifact_id,
        output_artifact_id=None,
        aspect_ratio=request.aspect_ratio,
        width=request.width,
        height=request.height,
        duration_seconds=request.duration_seconds,
        output_format=request.output_format,
        progress=None,
        idempotency_key=idempotency_key or None,
        attempt_number=0,
        created_at=now(),
    )
    session.add(job)
    session.flush()
    return job, True


def _check_transition(job: MediaJob, status: str) -> None:
    if status not in MEDIA_JOB_STATUSES:
        raise InvalidMediaRequestError("حالة مهمة وسائط غير معروفة")
    if job.status in ("completed", "failed", "cancelled", "expired"):
        raise InvalidMediaRequestError(
            f"لا يمكن تغيير حالة مهمة موقوفة نهائياً ({job.status})"
        )


def mark_submitted(job: MediaJob, *, provider: str,
                   provider_job_id: str) -> MediaJob:
    _check_transition(job, "submitted")
    job.provider = provider
    job.provider_job_id = provider_job_id
    job.status = "submitted"
    job.submitted_at = now()
    job.attempt_number = (job.attempt_number or 0) + 1
    return job


def mark_status(job: MediaJob, status: str, *,
                progress: float | None = None) -> MediaJob:
    _check_transition(job, status)
    job.status = status
    if progress is not None and 0 <= progress <= 100:
        job.progress = progress
    if status == "processing":
        job.last_polled_at = now()
    return job


def mark_completed(job: MediaJob, *, output_artifact_id: str,
                   progress: float = 100.0) -> MediaJob:
    _check_transition(job, "completed")
    job.status = "completed"
    job.output_artifact_id = output_artifact_id
    job.progress = progress
    job.completed_at = now()
    return job


def mark_failed(job: MediaJob, *, error_code: str,
                error_message: str | None = None) -> MediaJob:
    _check_transition(job, "failed")
    job.status = "failed"
    job.error_code = error_code[:64]
    if error_message and not contains_secret(error_message):
        job.error_message = error_message[:2000]
    else:
        job.error_message = "فشل توليد الوسائط لدى المزوّد"
    job.completed_at = now()
    return job


def mark_cancelled(job: MediaJob) -> MediaJob:
    _check_transition(job, "cancelled")
    job.status = "cancelled"
    job.cancelled_at = now()
    return job


def mark_resumable(job: MediaJob, *, error_code: str = "interrupted") -> MediaJob:
    """Interruption (restart, network loss): polling can resume later."""
    if job.status in ("completed", "cancelled", "expired"):
        raise InvalidMediaRequestError(
            f"لا يمكن تعليق مهمة بحالة {job.status}"
        )
    job.status = "resumable"
    job.error_code = error_code[:64]
    return job


def serialize_media_job(job: MediaJob) -> dict:
    """Safe JSON view: no provider credentials, no filesystem paths."""
    return {
        "id": job.id,
        "conversation_id": job.conversation_id,
        "message_id": job.message_id,
        "task_id": job.task_id,
        "media_type": job.media_type,
        "operation": job.operation,
        "provider": job.provider,
        "model": job.model,
        "provider_job_id": job.provider_job_id,
        "status": job.status,
        "input_artifact_id": job.input_artifact_id,
        "output_artifact_id": job.output_artifact_id,
        "aspect_ratio": job.aspect_ratio,
        "width": job.width,
        "height": job.height,
        "duration_seconds": job.duration_seconds,
        "output_format": job.output_format,
        "progress": job.progress,
        "attempt_number": job.attempt_number,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "created_at": job.created_at,
        "submitted_at": job.submitted_at,
        "completed_at": job.completed_at,
        "cancelled_at": job.cancelled_at,
        "last_polled_at": job.last_polled_at,
    }


def reset_for_retry(job: MediaJob) -> bool:
    """Allow an explicit user retry of a failed/cancelled/expired job.

    A `resumable` job with a provider_job_id resumes polling instead (the
    caller handles that); one without it may submit a new request. Attempt
    history is preserved in `attempt_number`.
    """
    if job.status == "resumable":
        return not job.provider_job_id
    if job.status not in ("failed", "cancelled", "expired"):
        return False
    job.status = "created"
    job.error_code = None
    job.error_message = None
    job.progress = None
    return True
