"""Provider selection for the Media Provider layer.

Selection rules (enforced here, before any submission):
1. An explicit user-selected provider is respected — never silently replaced.
2. Auto uses the configured default for the media type.
3. The provider must support the requested operation (capability check).
4. The effective model must be allowed by the provider.
5. Auto falls back to a configured fallback provider only when explicitly set.
6. A clear error is raised when no compatible provider is available.
Credentials never appear here or in any error; provider availability covers
missing credentials.
"""
from __future__ import annotations

from ..config import Settings, get_settings
from ..memory import contains_secret
from .errors import (
    InvalidDurationError,
    InvalidProviderModelError,
    UnavailableProviderError,
    UnsupportedFormatError,
)
from .models import MediaRequest
from .providers.base import MediaProvider, supports_operation
from .providers import registry


def _default_provider_name(settings: Settings, media_type: str) -> str:
    return settings.media_video_provider if media_type == "video" \
        else settings.media_image_provider


def _fallback_provider_name(settings: Settings, media_type: str) -> str:
    return settings.media_video_fallback_provider if media_type == "video" \
        else settings.media_image_fallback_provider


def _default_model(settings: Settings, media_type: str) -> str:
    return settings.media_video_model if media_type == "video" \
        else settings.media_image_model


def _check_model(provider: MediaProvider, model: str) -> None:
    caps = provider.capabilities
    if model and caps.supported_models and model not in caps.supported_models:
        raise InvalidProviderModelError()


def _check_capabilities(provider: MediaProvider, request: MediaRequest,
                        effective_model: str, max_duration: int) -> None:
    caps = provider.capabilities
    if not supports_operation(caps, request.media_type, request.operation):
        raise UnavailableProviderError("المزوّد المختار لا يدعم هذه العملية")
    _check_model(provider, effective_model)
    if request.duration_seconds is not None:
        limit = min(caps.max_duration_seconds, max_duration) \
            if caps.max_duration_seconds else max_duration
        if request.duration_seconds > limit:
            raise InvalidDurationError()
    if caps.supported_formats and request.output_format not in caps.supported_formats:
        raise UnsupportedFormatError()


def select_provider(request: MediaRequest, settings: Settings | None = None,
                    *, providers: list[MediaProvider] | None = None) -> MediaProvider:
    """Pick a compatible provider for a validated MediaRequest."""
    settings = settings or get_settings()
    available: list[MediaProvider] = providers if providers is not None \
        else registry.list_providers()

    effective_model = request.model or _default_model(settings, request.media_type)
    for candidate in (effective_model, request.provider):
        if candidate and contains_secret(candidate):
            raise InvalidProviderModelError()

    if request.provider != "auto":
        provider = next((p for p in available
                         if p.capabilities.name == request.provider), None)
        if provider is None or not provider.available:
            raise UnavailableProviderError("المزوّد المختار غير متوفر")
        _check_capabilities(provider, request, effective_model,
                            settings.media_video_max_duration_seconds
                            if request.media_type == "video" else 600)
        return provider

    candidates: list[MediaProvider] = []
    default_name = _default_provider_name(settings, request.media_type)
    if default_name and default_name != "auto":
        candidates.extend(p for p in available if p.capabilities.name == default_name)
    fallback_name = _fallback_provider_name(settings, request.media_type)
    if fallback_name:
        candidates.extend(p for p in available if p.capabilities.name == fallback_name
                          and p not in candidates)
    candidates.extend(p for p in available if p not in candidates)

    for provider in candidates:
        if not provider.available:
            continue
        caps = provider.capabilities
        if not supports_operation(caps, request.media_type, request.operation):
            continue
        try:
            _check_capabilities(provider, request, effective_model,
                                settings.media_video_max_duration_seconds
                                if request.media_type == "video" else 600)
        except (InvalidProviderModelError, InvalidDurationError, UnsupportedFormatError):
            continue
        return provider

    raise UnavailableProviderError("لا يوجد مزوّد وسائط متوفر لهذه العملية")
