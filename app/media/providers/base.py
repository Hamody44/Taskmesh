"""Provider abstraction for the Media Provider layer.

Every external vendor is hidden behind the MediaProvider protocol. Providers
return normalized internal objects only — never raw vendor payloads — and
must never leak API keys. Errors are either MediaTemporaryError (retry makes
sense) or MediaPermanentError (retry will not help).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from ..models import MediaRequest
from ...memory import contains_secret


@dataclass(frozen=True)
class ProviderCapabilities:
    name: str
    supports_image_generation: bool = False
    supports_image_editing: bool = False
    supports_video_generation: bool = False
    supports_video_editing: bool = False
    supports_video_audio: bool = False
    supports_reference_images: bool = False
    supports_cancellation: bool = False
    supports_progress: bool = False
    supported_formats: tuple[str, ...] = ()
    supported_models: tuple[str, ...] = ()
    max_duration_seconds: int | None = None
    max_output_bytes: int | None = None


@dataclass(frozen=True)
class ProviderSubmission:
    provider: str
    provider_job_id: str
    status: str = "submitted"
    submitted: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderStatus:
    provider: str
    provider_job_id: str
    status: str
    progress: float | None = None
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class ProviderDownload:
    provider: str
    provider_job_id: str
    data: bytes
    mime_type: str
    filename: str
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None
    frame_rate: float | None = None
    video_codec: str | None = None
    has_audio: bool | None = None


class MediaProvider(Protocol):
    """Async provider interface. Implementations must be safe to call
    concurrently and must apply their own timeouts to network calls."""

    @property
    def capabilities(self) -> ProviderCapabilities: ...

    @property
    def available(self) -> bool:
        """False when credentials/config for this provider are missing."""

    async def generate_image(self, request: MediaRequest) -> ProviderSubmission: ...

    async def edit_image(self, request: MediaRequest) -> ProviderSubmission: ...

    async def generate_video(self, request: MediaRequest) -> ProviderSubmission: ...

    async def get_status(self, provider_job_id: str) -> ProviderStatus: ...

    async def cancel(self, provider_job_id: str) -> None: ...

    async def download_result(self, provider_job_id: str) -> ProviderDownload: ...


def supports_operation(caps: ProviderCapabilities, media_type: str, operation: str) -> bool:
    table = {
        ("image", "generate"): caps.supports_image_generation,
        ("image", "edit"): caps.supports_image_editing,
        ("video", "generate"): caps.supports_video_generation,
        ("video", "edit"): caps.supports_video_editing,
    }
    return bool(table.get((media_type, operation)))


def safe_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Sanitize provider metadata before it reaches storage or responses."""
    clean: dict[str, Any] = {}
    for key, value in (metadata or {}).items():
        text = f"{key}={value}"
        if contains_secret(text):
            continue
        clean[str(key)[:100]] = value
    return clean
