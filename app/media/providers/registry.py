"""Provider registry: name → provider instance.

Registry entries are populated at startup from configuration (Phase 4).
Credentials stay inside provider instances; the registry never exposes them.
"""
from __future__ import annotations

from .base import MediaProvider, ProviderCapabilities, supports_operation

_REGISTRY: dict[str, MediaProvider] = {}


def register_provider(provider: MediaProvider) -> None:
    _REGISTRY[provider.capabilities.name] = provider


def get_provider(name: str) -> MediaProvider | None:
    return _REGISTRY.get(name)


def list_providers() -> list[MediaProvider]:
    return list(_REGISTRY.values())


def clear_registry() -> None:
    _REGISTRY.clear()


__all__ = [
    "MediaProvider", "ProviderCapabilities", "supports_operation",
    "register_provider", "get_provider", "list_providers", "clear_registry",
]
