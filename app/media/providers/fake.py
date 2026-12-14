"""Deterministic fake provider for tests. Never calls external APIs."""
from __future__ import annotations

import asyncio

from ..errors import MediaPermanentError, MediaTemporaryError
from ..models import MediaRequest
from .base import (
    ProviderCapabilities,
    ProviderDownload,
    ProviderStatus,
    ProviderSubmission,
)


class FakeMediaProvider:
    """Configurable fake: script outcomes per operation, job lifecycle in
    memory (submit → processing → completed), optional cancellation."""

    def __init__(self, name: str = "fake", *, available: bool = True,
                 capabilities: ProviderCapabilities | None = None,
                 poll_count_to_complete: int = 1,
                 fail_submit: Exception | None = None,
                 fail_status: Exception | None = None,
                 fail_download: Exception | None = None,
                 poll_delay: float = 0.0,
                 result_bytes: bytes | None = None,
                 result_mime: str | None = None) -> None:
        self._name = name
        self._available = available
        self._capabilities = capabilities or ProviderCapabilities(
            name=name,
            supports_image_generation=True,
            supports_image_editing=True,
            supports_video_generation=True,
            supports_video_audio=False,
            supports_reference_images=True,
            supports_cancellation=True,
            supports_progress=True,
            supported_formats=("png", "jpg", "mp4"),
            supported_models=("fake-image-1", "fake-video-1"),
            max_duration_seconds=60,
        )
        self.poll_count_to_complete = poll_count_to_complete
        self.fail_submit = fail_submit
        self.fail_status = fail_status
        self.fail_download = fail_download
        self.poll_delay = poll_delay
        self.result_bytes = result_bytes
        self.result_mime = result_mime
        self.jobs: dict[str, dict] = {}
        self.cancelled: list[str] = []
        self.submit_calls: list[MediaRequest] = []
        self._counter = 0

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._capabilities

    @property
    def available(self) -> bool:
        return self._available

    def _new_job_id(self) -> str:
        self._counter += 1
        return f"{self._name}-job-{self._counter}"

    async def _submit(self, request: MediaRequest, kind: str) -> ProviderSubmission:
        self.submit_calls.append(request)
        if self.fail_submit is not None:
            raise self.fail_submit
        job_id = self._new_job_id()
        self.jobs[job_id] = {
            "kind": kind, "request": request, "polls": 0,
            "status": "processing", "cancelled": False,
        }
        return ProviderSubmission(provider=self._name, provider_job_id=job_id)

    async def generate_image(self, request: MediaRequest) -> ProviderSubmission:
        return await self._submit(request, "image_generate")

    async def edit_image(self, request: MediaRequest) -> ProviderSubmission:
        return await self._submit(request, "image_edit")

    async def generate_video(self, request: MediaRequest) -> ProviderSubmission:
        return await self._submit(request, "video_generate")

    async def get_status(self, provider_job_id: str) -> ProviderStatus:
        if self.fail_status is not None:
            raise self.fail_status
        job = self.jobs.get(provider_job_id)
        if job is None:
            return ProviderStatus(provider=self._name, provider_job_id=provider_job_id,
                                  status="expired",
                                  error_code="unknown_job",
                                  error_message="المهمة غير معروفة لدى المزوّد")
        if job["cancelled"]:
            return ProviderStatus(provider=self._name, provider_job_id=provider_job_id,
                                  status="cancelled")
        job["polls"] += 1
        if self.poll_delay:
            await asyncio.sleep(self.poll_delay)
        if job["polls"] >= self.poll_count_to_complete:
            job["status"] = "completed"
            return ProviderStatus(provider=self._name, provider_job_id=provider_job_id,
                                  status="completed", progress=100.0)
        return ProviderStatus(provider=self._name, provider_job_id=provider_job_id,
                              status="processing")

    async def cancel(self, provider_job_id: str) -> None:
        job = self.jobs.get(provider_job_id)
        if job is not None:
            job["cancelled"] = True
        self.cancelled.append(provider_job_id)

    async def download_result(self, provider_job_id: str) -> ProviderDownload:
        if self.fail_download is not None:
            raise self.fail_download
        job = self.jobs.get(provider_job_id)
        request: MediaRequest = job["request"]
        is_video = request.media_type == "video"
        mime = self.result_mime or ("video/mp4" if is_video else "image/png")
        data = self.result_bytes or (
            b"FAKE-" + request.output_format.encode() + b"-" + provider_job_id.encode())
        return ProviderDownload(
            provider=self._name, provider_job_id=provider_job_id, data=data,
            mime_type=mime,
            filename=f"{provider_job_id}.{request.output_format}",
            width=request.width or 1024, height=request.height or 576,
            duration_seconds=request.duration_seconds if is_video else None,
            video_codec="h264" if is_video else None,
            has_audio=request.audio if is_video else None,
        )
