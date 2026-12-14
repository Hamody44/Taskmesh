"""Media generation service: image generation and image editing.

Flow per request: validate → select provider (capability-checked) → create
an idempotent MediaJob → submit to the provider → poll → download → validate
the output → create a MediaArtifact → link it to the job. Image editing
validates input-artifact ownership and always writes a separate output
artifact; the original is never overwritten.

No vendor API is called here — providers come from the registry (fakes in
tests). Output validation is deterministic (magic bytes + dimension headers),
with no new dependencies.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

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
    UnavailableProviderError,
)
from .models import MediaRequest, expected_mime
from .providers.base import ProviderDownload, supports_operation
from .providers import registry
from .routing import select_provider

_MAX_POLL_CALLS = 10


def _inspect_image(data: bytes) -> tuple[str | None, int | None, int | None]:
    """Return (format, width, height) from magic bytes, or (None, None, None)
    when the bytes are not a recognizable PNG/JPEG/WebP image."""
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        return "png", width, height
    if data.startswith(b"\xff\xd8\xff"):
        index = 2
        while index + 9 < len(data):
            if data[index] != 0xFF:
                break
            marker = data[index + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                index += 2
                continue
            if index + 4 > len(data):
                break
            length = int.from_bytes(data[index + 2:index + 4], "big")
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                if index + 9 <= len(data):
                    height = int.from_bytes(data[index + 5:index + 7], "big")
                    width = int.from_bytes(data[index + 7:index + 9], "big")
                    return "jpeg", width, height
                break
            index += 2 + length
        return "jpeg", None, None
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp", None, None
    return None, None, None


def _validate_image_output(download: ProviderDownload, settings: Settings
                           ) -> tuple[str, int | None, int | None]:
    """Validate the downloaded image and return its real (mime, width, height).

    The requested output format is a preference for the provider; the actual
    accepted format is whatever the downloaded bytes really are (any supported
    image format), so a valid JPEG/WebP result is never rejected only because
    PNG was requested.
    """
    if not download.data:
        raise MediaPermanentError("النتيجة فارغة")
    if len(download.data) > settings.media_max_output_bytes:
        raise MediaPermanentError("حجم النتيجة يتجاوز الحد المسموح")
    image_format, width, height = _inspect_image(download.data)
    if image_format is None:
        raise MediaPermanentError("النتيجة ليست صورة صالحة")
    mime = expected_mime("jpg" if image_format == "jpeg" else image_format)
    assert mime is not None
    return mime, width, height


def process_image_provider_result(session: Session, job: MediaJob,
                                  download: ProviderDownload, *,
                                  message_id: str | None = None,
                                  submitted_prompt: str | None = None,
                                  settings: Settings | None = None) -> MediaJob:
    """Validate a downloaded image result, create the artifact, complete the job."""
    settings = settings or get_settings()
    mime, width, height = _validate_image_output(download, settings)
    metadata: dict = {"provider_job_id": download.provider_job_id}
    if submitted_prompt:
        metadata["submitted_prompt"] = submitted_prompt[:2000]
    existing = artifact_store.find_artifact_for_job(session, job.id)
    if existing is not None:
        artifact = existing
    else:
        artifact = artifact_store.save_media_artifact(
            session,
            data=download.data, mime_type=mime, media_type="image",
            conversation_id=job.conversation_id, message_id=message_id or job.message_id,
            media_job_id=job.id, width=width or job.width, height=height or job.height,
            provider=job.provider,
            provider_metadata=metadata,
            settings=settings,
        )
    job_store.mark_completed(job, output_artifact_id=artifact.id)
    return job


async def _submit_image(provider, request: MediaRequest):
    if request.operation == "edit":
        return await provider.edit_image(request)
    return await provider.generate_image(request)


async def create_image_job(session: Session, request: MediaRequest, *,
                           conversation_id: str, message_id: str | None = None,
                           idempotency_key: str | None = None,
                           settings: Settings | None = None,
                           max_polls: int = _MAX_POLL_CALLS) -> tuple[MediaJob, bool]:
    """Create (idempotently) and run an image generation/editing job."""
    settings = settings or get_settings()
    request = await _validate_request(session, request,
                                      conversation_id=conversation_id)
    job, created = job_store.create_media_job(
        session, request, conversation_id=conversation_id, message_id=message_id,
        idempotency_key=idempotency_key,
    )
    if not created:
        return job, False
    return await _run_image_job(session, job, request, settings, max_polls), True


async def _validate_request(session: Session, request: MediaRequest, *,
                            conversation_id: str) -> MediaRequest:
    from .models import validate_media_request

    return validate_media_request(
        request, conversation_id=conversation_id,
        artifact_owner=lambda artifact_id: artifact_store.artifact_owner(session, artifact_id),
    )


async def _run_image_job(session: Session, job: MediaJob, request: MediaRequest,
                         settings: Settings, max_polls: int) -> MediaJob:
    try:
        provider = select_provider(request, settings)
        if not supports_operation(provider.capabilities, request.media_type,
                                  request.operation):
            raise MediaPermanentError("المزوّد لا يدعم هذه العملية")
        job_store.mark_status(job, "queued")
        session.flush()
        from dataclasses import replace

        from .prompt_enhancer import enhance_image_prompt

        submit_request = replace(request,
                                 prompt=enhance_image_prompt(request.prompt))
        submission = await _submit_image(provider, submit_request)
        submitted_prompt = submit_request.prompt
        job_store.mark_submitted(job, provider=provider.capabilities.name,
                                 provider_job_id=submission.provider_job_id)
        status = await provider.get_status(submission.provider_job_id)
        polls = 0
        while status.status not in ("completed", "failed", "cancelled", "expired") \
                and polls < max_polls:
            status = await provider.get_status(submission.provider_job_id)
            polls += 1
        if status.status == "cancelled":
            job_store.mark_cancelled(job)
            return job
        if status.status == "expired":
            job_store.mark_failed(job, error_code="provider_job_expired",
                                  error_message="انتهت مهمة المزوّد قبل اكتمالها")
            return job
        if status.status == "failed":
            job_store.mark_failed(job, error_code=status.error_code or "provider_error",
                                  error_message=status.error_message or "")
            return job
        if status.status != "completed":
            job_store.mark_resumable(job, error_code="still_processing")
            return job
        download = await provider.download_result(submission.provider_job_id)
        return process_image_provider_result(session, job, download,
                                             settings=settings,
                                             submitted_prompt=submitted_prompt)
    except MediaTemporaryError as exc:
        job_store.mark_resumable(job, error_code="provider_temporary_error")
        job.error_message = str(exc)[:500]
        return job
    except UnavailableProviderError as exc:
        job_store.mark_failed(job, error_code="provider_unavailable",
                              error_message=str(exc))
        return job
    except MediaError as exc:
        job_store.mark_failed(job, error_code="media_error", error_message=str(exc))
        return job


def get_image_job(session: Session, job_id: str, *,
                  conversation_id: str) -> MediaJob | None:
    """Ownership-checked job lookup for API surfaces."""
    job = job_store.get_media_job(session, job_id)
    if job is None or job.conversation_id != conversation_id:
        return None
    return job


def require_editable_input_artifact(session: Session, artifact_id: str | None, *,
                                    conversation_id: str):
    if not artifact_id:
        raise MissingArtifactError()
    artifact = artifact_store.get_media_artifact(session, artifact_id)
    if artifact is None:
        raise MissingArtifactError()
    if artifact.conversation_id != conversation_id:
        raise UnauthorizedArtifactError()
    return artifact


def available_providers() -> list[str]:
    return [p.capabilities.name for p in registry.list_providers() if p.available]


def _request_from_job(job: MediaJob) -> MediaRequest:
    return MediaRequest(
        media_type=job.media_type, operation=job.operation, prompt=job.prompt,
        input_artifact_id=job.input_artifact_id, aspect_ratio=job.aspect_ratio,
        width=job.width, height=job.height,
        duration_seconds=job.duration_seconds,
        output_format=job.output_format
        or ("mp4" if job.media_type == "video" else "png"),
    )


async def retry_media_job(session: Session, job: MediaJob, *,
                          settings: Settings | None = None) -> MediaJob:
    """Explicit user retry: failed/cancelled/expired jobs submit a new
    provider request; the attempt history is preserved."""
    settings = settings or get_settings()
    if job.status == "resumable" and job.provider_job_id:
        job_store.mark_status(job, "submitted")
        return job
    if not job_store.reset_for_retry(job):
        return job
    request = _request_from_job(job)
    if job.media_type == "video":
        from .video import submit_video_request

        await submit_video_request(session, job, request, settings)
        return job
    return await _run_image_job(session, job, request, settings, _MAX_POLL_CALLS)
