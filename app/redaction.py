"""Secret redaction for logs, stored errors, and provider error bodies.

API keys, tokens, and account IDs from the environment must never appear in
application logs, task error records, API responses, the repository, or Drive
files. Every provider error message passes through `redact_secrets` before it
is stored or printed.
"""
from __future__ import annotations

import re

from .config import Settings, get_settings

_BEARER_PATTERN = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+")
_KEY_PARAM_PATTERN = re.compile(r"(?i)([?&]?(?:key|api[_-]?key|token|access[_-]?token)=)[^&\s\"']+")


def _secret_values(settings: Settings) -> list[str]:
    return [
        value
        for value in (
            settings.cohere_api_key,
            settings.gemini_api_key,
            settings.cloudflare_api_token,
            settings.cloudflare_account_id,
            settings.openrouter_api_key,
        )
        if value
    ]


def redact_secrets(text: str, settings: Settings | None = None) -> str:
    """Remove known credentials and credential-shaped strings from text."""
    if not text:
        return text
    settings = settings or get_settings()
    for secret in _secret_values(settings):
        text = text.replace(secret, "[redacted]")
    text = _BEARER_PATTERN.sub(r"\1[redacted]", text)
    text = _KEY_PARAM_PATTERN.sub(r"\1[redacted]", text)
    return text
