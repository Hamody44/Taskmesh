"""Task executors: Gemini (Google AI Studio) and Cloudflare Workers AI.

OpenRouter must never appear here: it coordinates routing only and is never an
executor. Claude and Groq are not used anywhere in this application.
"""
from __future__ import annotations

from typing import Any, Callable

from .config import get_settings
from .http_client import ProviderError, post_json

GEMINI_EXECUTOR = "gemini"
CLOUDFLARE_EXECUTOR = "cloudflare"


def _extract_gemini_text(response: dict[str, Any]) -> str:
    candidates = response.get("candidates") or []
    if not candidates:
        raise ProviderError("Gemini response had no candidates.", retryable=True)
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(str(part.get("text", "")) for part in parts if isinstance(part, dict))
    if not text.strip():
        raise ProviderError("Gemini returned an empty response.", retryable=True)
    return text


def call_gemini(prompt: str) -> str:
    settings = get_settings()
    if not settings.gemini_api_key:
        raise ProviderError("GEMINI_API_KEY is not configured.", retryable=False)
    if not settings.gemini_model:
        raise ProviderError("GEMINI_MODEL is not configured.", retryable=False)
    response = post_json(
        f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent",
        {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": "أكمل المهمة التالية للمستخدم. إذا كانت ناقصة فاطلب التوضيح.\n\n" + prompt}
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.4, "maxOutputTokens": 2048},
        },
        headers={"x-goog-api-key": settings.gemini_api_key},
    )
    return _extract_gemini_text(response)


def call_cloudflare(prompt: str) -> str:
    settings = get_settings()
    if not (settings.cloudflare_account_id and settings.cloudflare_api_token and settings.cloudflare_model):
        raise ProviderError("Cloudflare Workers AI is not fully configured.", retryable=False)
    response = post_json(
        f"https://api.cloudflare.com/client/v4/accounts/{settings.cloudflare_account_id}/ai/run/{settings.cloudflare_model}",
        {
            "messages": [
                {"role": "system", "content": "أكمل المهمة التالية للمستخدم. إذا كانت ناقصة فاطلب التوضيح."},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 2048,
        },
        headers={"Authorization": f"Bearer {settings.cloudflare_api_token}"},
    )
    result = response.get("result")
    if result is None:
        raise ProviderError("Cloudflare response had no result.", retryable=True)
    if isinstance(result, dict):
        text = result.get("response")
        if text is None:
            raise ProviderError("Cloudflare response had no text field.", retryable=True)
        return str(text)
    return str(result)


EXECUTE: dict[str, Callable[[str], str]] = {
    GEMINI_EXECUTOR: call_gemini,
    CLOUDFLARE_EXECUTOR: call_cloudflare,
}
