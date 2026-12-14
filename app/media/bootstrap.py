"""Startup registration of configured real media providers.

Gated by explicit MEDIA_ENABLE_* flags (default off) so nothing ever calls
an external API implicitly. Credentials come from the existing CLOUDFLARE_*
and GEMINI_* variables — no new secrets are introduced.
"""
from __future__ import annotations

from ..config import Settings, get_settings
from .providers.registry import get_provider, register_provider


def register_configured_providers(settings: Settings | None = None) -> list[str]:
    settings = settings or get_settings()
    registered: list[str] = []

    if settings.media_enable_cloudflare:
        from .providers.cloudflare import CloudflareImageProvider

        if get_provider("cloudflare") is None:
            provider = CloudflareImageProvider(settings)
            if provider.available:
                register_provider(provider)
                registered.append("cloudflare")

    if settings.media_enable_gemini:
        from .providers.gemini import GeminiImageProvider

        if get_provider("gemini") is None:
            provider = GeminiImageProvider(settings)
            if provider.available:
                register_provider(provider)
                registered.append("gemini")

    return registered
