"""Video generation: asynchronous MediaJob lifecycle.

A video request creates an idempotent MediaJob and submits it to the
provider, persisting the provider job ID immediately; the HTTP request
never waits for the video. Polling happens in the worker cycle
(poll_active_media_jobs). Progress is reported only when the provider
really exposes it — never invented. Cancellation uses the provider when
supported; otherwise the job is cancelled locally and polling stops.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings, get_settings
from ..models import MediaJob
from . import artifacts as artifact_store
from . import jobs as job_store
from .errors import (
    MediaError,
    MediaPermanentError,
    MediaTemporaryError,
    MissingArtifactError,
    UnauthorizedArtifactError,
)
from .models import MediaRequest, expected_mime
from .providers import registry
from .providers.base import ProviderDownload
from .routing import select_provider

_ACTIVE_POLL_STATUSES = ("submitted", "processing", "downloading", "resumable")
_POLL_BATCH = 20


def _probe_video(path) -> dict | None:
    """ffprobe validation when available; None otherwise (fallback is
    magic-byte + size validation)."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        raw = subprocess.run(
            [ffprobe, "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", str(path)],
            capture_output=True, timeout=30,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if raw.returncode != 0:
        return None
    try:
        data = json.loads(raw.stdout.decode("utf-8", "replace"))
    except ValueError:
        return None
    fmt = data.get("format") or {}
    video_stream = next((s for s in data.get("streams", [])
                         if s.get("codec_type") == "video"), None)
    if video_stream is None:
        return None
    return {
        "duration_seconds": float(fmt["duration"]) if fmt.get("duration") else None,
        "video_codec": video_stream.get("codec_name"),
        "width": int(video_stream["width"]) if video_stream.get("width") else None,
        "height": int(video_stream["height"]) if video_stream.get("height") else None,
        "frame_rate": video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate"),
        "has_audio": any(s.get("codec_type") == "audio" for s in data.get("streams", [])),
    }


def _validate_video_output(download: ProviderDownload, request: MediaRequest,
                           settings: Settings) -> None:
    expected = expected_mime(request.output_format)
    if expected and download.mime_type != expected:
        raise MediaPermanentError("نوع MIME للنتيجة لا يطابق الصيغة المطلوبة")
    if not download.data:
        raise MediaPermanentError("النتيجة فارغة")
    if len(download.data) > settings.media_max_output_bytes:
        raise MediaPermanentError("حجم النتيجة يتجاوز الحد المسموح")
    data = download.data
    fmt = request.output_format
    if fmt == "mp4" and data[4:8] != b"ftyp":
        raise MediaPermanentError("النتيجة ليست ملف فيديو MP4 صالحاً")
    if fmt == "webm" and not data.startswith(b"\x1a\x45\xdf\xa3"):
        raise MediaPermanentError("النتيجة ليست ملف فيديو WebM صالحاً")


async def create_video_job(session: Session, request: MediaRequest, *,
                           conversation_id: str, message_id: str | None = None,
                           idempotency_key: str | None = None,
                           settings: Settings | None = None) -> tuple[MediaJob, bool]:
    """Validate, create the idempotent MediaJob, and submit — returning
    immediately with the provider job ID persisted. Polling is separate."""
    settings = settings or get_settings()
    from .models import validate_media_request
    from .service import _validate_request

    request = await _validate_request(session, request, conversation_id=conversation_id)
    job, created = job_store.create_media_job(
        session, request, conversation_id=conversation_id, message_id=message_id,
        idempotency_key=idempotency_key,
    )
    if not created:
        return job, False
    await submit_video_request(session, job, request, settings)
    return job, True


async def submit_video_request(session: Session, job: MediaJob,
                               request: MediaRequest, settings: Settings) -> None:
    """Queue + submit a video request for an existing (retried) job."""
    provider = select_provider(request, settings)
    job_store.mark_status(job, "queued")
    session.flush()
    try:
        submission = await asyncio.wait_for(
            provider.generate_video(request),
            timeout=settings.media_provider_timeout_seconds)
        job_store.mark_submitted(job, provider=provider.capabilities.name,
                                 provider_job_id=submission.provider_job_id)
    except MediaTemporaryError as exc:
        job_store.mark_resumable(job, error_code="provider_temporary_error")
        job.error_message = str(exc)[:500]
    except (asyncio.TimeoutError, TimeoutError):
        job_store.mark_resumable(job, error_code="provider_timeout")
    except MediaError as exc:
        job_store.mark_failed(job, error_code="media_error", error_message=str(exc))


async def poll_media_job(session: Session, job: MediaJob, *,
                         settings: Settings | None = None) -> MediaJob:
    """One polling cycle for an active MediaJob."""
    settings = settings or get_settings()
    if job.status not in _ACTIVE_POLL_STATUSES:
        return job
    provider = registry.get_provider(job.provider or "")
    if provider is None:
        job_store.mark_resumable(job, error_code="provider_missing")
        job.error_message = (
            f"مزوّد المهمة غير مسجل على الخادم ({job.provider}) — "
            "أعد المحاولة بعد إعادة النشر وتفعيل المزوّد")
        return job
    timeout = settings.media_provider_timeout_seconds
    try:
        status = await asyncio.wait_for(
            provider.get_status(job.provider_job_id), timeout=timeout)
        caps = provider.capabilities
        if status.status == "completed":
            job_store.mark_status(job, "downloading")
            session.flush()
            download = await asyncio.wait_for(
                provider.download_result(job.provider_job_id), timeout=timeout)
            return process_video_download(session, job, download, settings=settings)
        if status.status == "failed":
            return job_store.mark_failed(
                job, error_code=status.error_code or "provider_error",
                error_message=status.error_message or "")
        if status.status == "cancelled":
            return job_store.mark_cancelled(job)
        if status.status == "expired":
            return job_store.mark_failed(
                job, error_code="provider_job_expired",
                error_message="انتهت مهمة المزوّد قبل اكتمالها")
        progress = status.progress if caps.supports_progress else None
        return job_store.mark_status(job, "processing", progress=progress)
    except MediaTemporaryError as exc:
        job_store.mark_resumable(job, error_code="provider_temporary_error")
        job.error_message = str(exc)[:500]
        return job
    except (asyncio.TimeoutError, TimeoutError):
        job_store.mark_resumable(job, error_code="provider_timeout")
        return job
    except MediaError as exc:
        job_store.mark_failed(job, error_code="media_error", error_message=str(exc))
        return job


def process_video_download(session: Session, job: MediaJob,
                           download: ProviderDownload, *,
                           settings: Settings | None = None) -> MediaJob:
    """Validate a downloaded video, create the artifact, complete the job."""
    settings = settings or get_settings()
    request = MediaRequest(
        media_type="video", operation=job.operation, prompt=job.prompt,
        output_format=job.output_format or "mp4",
        duration_seconds=job.duration_seconds,
    )
    _validate_video_output(download, request, settings)
    artifact = artifact_store.find_artifact_for_job(session, job.id)
    if artifact is None:
        artifact = artifact_store.save_media_artifact(
            session,
            data=download.data, mime_type=download.mime_type, media_type="video",
            conversation_id=job.conversation_id, message_id=job.message_id,
            media_job_id=job.id,
            width=download.width, height=download.height,
            duration_seconds=download.duration_seconds or job.duration_seconds,
            provider=job.provider,
            provider_metadata={"provider_job_id": download.provider_job_id},
            settings=settings,
        )
        probe = _probe_video(artifact_store.artifact_path(artifact, settings))
        if probe is not None:
            metadata = dict(artifact.provider_metadata or {})
            metadata.update({k: v for k, v in probe.items() if v is not None})
            artifact.provider_metadata = metadata
            if probe.get("width"):
                artifact.width = probe["width"]
            if probe.get("height"):
                artifact.height = probe["height"]
            if probe.get("duration_seconds"):
                artifact.duration_seconds = probe["duration_seconds"]
            session.flush()
    return job_store.mark_completed(job, output_artifact_id=artifact.id)


def cancel_media_job(session: Session, job_id: str, *, conversation_id: str) -> MediaJob | None:
    """Cancel an owned job. Uses the provider when it supports cancellation;
    otherwise the job is cancelled locally and polling stops."""
    job = job_store.get_media_job(session, job_id)
    if job is None or job.conversation_id != conversation_id:
        return None
    if job.status in ("completed", "failed", "cancelled", "expired"):
        return job
    provider = registry.get_provider(job.provider or "")
    if provider is not None and provider.capabilities.supports_cancellation \
            and job.provider_job_id:
        try:
            asyncio.run(provider.cancel(job.provider_job_id))
        except MediaError:
            pass
    return job_store.mark_cancelled(job)


def get_owned_media_job(session: Session, job_id: str, *,
                        conversation_id: str) -> MediaJob | None:
    job = job_store.get_media_job(session, job_id)
    if job is None or job.conversation_id != conversation_id:
        return None
    return job


def poll_active_media_jobs(session_factory: sessionmaker, *,
                           settings: Settings | None = None) -> int:
    """Worker-cycle entry point: poll every active media job once."""
    settings = settings or get_settings()
    with session_factory() as session:
        jobs = list(session.scalars(
            select(MediaJob)
            .where(MediaJob.status.in_(_ACTIVE_POLL_STATUSES))
            .order_by(MediaJob.created_at)
            .limit(_POLL_BATCH)
        ))
    polled = 0
    for job_id in [job.id for job in jobs]:
        with session_factory() as session:
            job = job_store.get_media_job(session, job_id)
            if job is None:
                continue
            asyncio.run(poll_media_job(session, job, settings=settings))
            session.commit()
            polled += 1
    return polled
