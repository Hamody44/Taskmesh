"""Recovery for interrupted MediaJobs (restarts, network loss, crashes).

Rules:
- A job with a provider_job_id resumes polling only — a new provider request
  is never submitted automatically.
- If the output artifact already exists, the job is completed from it (a
  newer successful artifact is never overwritten by an older attempt).
- Jobs stuck before submission (crash between creation and submit) become
  `resumable`; the user retries explicitly to submit a new request.
- Cleanup of abandoned files/expired jobs lives in artifacts.cleanup.
"""
from __future__ import annotations

import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import MediaJob
from . import artifacts as artifact_store
from . import jobs as job_store

# A never-submitted job older than this is considered stalled (crash between
# creation and submission). Well above any normal submit latency.
STALLED_SECONDS = 600
_PRE_SUBMIT_STATUSES = ("created", "queued")


def recover_media_jobs(session: Session, *, settings: Settings | None = None,
                       now_ts: float | None = None) -> dict[str, int]:
    """Worker-cycle entry point: bring interrupted MediaJobs to a safe state."""
    settings = settings or get_settings()
    current = now_ts if now_ts is not None else time.time()
    stats = {"recovered_artifact": 0, "stalled_to_resumable": 0}

    active = list(session.scalars(
        select(MediaJob)
        .where(MediaJob.status.in_(("submitted", "processing", "downloading",
                                    "post_processing", "resumable")))
        .order_by(MediaJob.created_at)
    ))
    for job in active:
        existing = artifact_store.find_artifact_for_job(session, job.id)
        if existing is not None:
            job_store.mark_completed(job, output_artifact_id=existing.id)
            stats["recovered_artifact"] += 1

    stalled = list(session.scalars(
        select(MediaJob)
        .where(MediaJob.status.in_(_PRE_SUBMIT_STATUSES),
               MediaJob.created_at < current - STALLED_SECONDS)
    ))
    for job in stalled:
        if job.provider_job_id:
            continue
        existing = artifact_store.find_artifact_for_job(session, job.id)
        if existing is not None:
            job_store.mark_completed(job, output_artifact_id=existing.id)
            stats["recovered_artifact"] += 1
            continue
        job.status = "resumable"
        job.error_code = "interrupted_before_submit"
        job.error_message = "توقفت المهمة قبل الإرسال — أعد المحاولة لبدء توليد جديد"
        stats["stalled_to_resumable"] += 1

    if stats["recovered_artifact"] or stats["stalled_to_resumable"]:
        session.flush()
    return stats
