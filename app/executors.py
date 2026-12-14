"""Task executors: Gemini, Cloudflare Workers AI, and OpenRouter (free only).

Cohere must never appear here: it coordinates routing only and is never an
executor. Claude and Groq are not used anywhere in this application.

Every executor takes an optional model recommended by the coordinator, but the
model is validated against the free-tier allowlist (app/allowlist.py). If a
free model is unavailable or misconfigured, a clear error is raised — never a
silent switch to a paid model or paid route.
"""
from __future__ import annotations

from typing import Any, Callable, Iterator

from .allowlist import model_allowed
from .config import get_settings
from .executors_provider_ids import CLOUDFLARE_EXECUTOR, CUSTOM_EXECUTOR, GEMINI_EXECUTOR, OPENROUTER_EXECUTOR
from .http_client import ProviderError, post_json, stream_sse


def _resolve_model(provider: str, requested: str | None, configured: str,
                   credential_present: bool) -> str:
    model = requested or configured
    if not credential_present:
        raise ProviderError(
            f"{provider.upper()} executor is not configured (missing API credential).",
            retryable=False,
        )
    if not model:
        raise ProviderError(
            f"{provider.upper()} executor has no model configured.", retryable=False
        )
    if not model_allowed(provider, model):
        raise ProviderError(
            f"Model {model!r} is not an allowed free-tier {provider.upper()} model; "
            "refusing to fall back to a paid model.",
            retryable=False,
        )
    return model


def _extract_gemini_text(response: dict[str, Any]) -> str:
    candidates = response.get("candidates") or []
    if not candidates:
        raise ProviderError("Gemini response had no candidates.", retryable=True)
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(str(part.get("text", "")) for part in parts if isinstance(part, dict))
    if not text.strip():
        raise ProviderError("Gemini returned an empty response.", retryable=True)
    return text


def call_gemini(prompt: str, model: str | None = None) -> str:
    settings = get_settings()
    model = _resolve_model(
        GEMINI_EXECUTOR, model, settings.gemini_model, bool(settings.gemini_api_key)
    )
    response = post_json(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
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


def call_cloudflare(prompt: str, model: str | None = None) -> str:
    settings = get_settings()
    model = _resolve_model(
        CLOUDFLARE_EXECUTOR, model, settings.cloudflare_model, bool(settings.cloudflare_api_token)
    )
    response = post_json(
        f"https://api.cloudflare.com/client/v4/accounts/{settings.cloudflare_account_id}/ai/run/{model}",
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


def call_openrouter(prompt: str, model: str | None = None) -> str:
    settings = get_settings()
    model = _resolve_model(
        OPENROUTER_EXECUTOR, model, settings.openrouter_model, bool(settings.openrouter_api_key)
    )
    if not model.endswith(":free"):
        raise ProviderError(
            f"OpenRouter model {model!r} is not a free variant; refusing to use a paid model.",
            retryable=False,
        )
    response = post_json(
        "https://openrouter.ai/api/v1/chat/completions",
        {
            "model": model,
            "messages": [
                {"role": "system", "content": "أكمل المهمة التالية للمستخدم. إذا كانت ناقصة فاطلب التوضيح."},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 2048,
        },
        headers={"Authorization": f"Bearer {settings.openrouter_api_key}", "X-Title": "workshop"},
    )
    choices = response.get("choices") or []
    if not choices:
        raise ProviderError("OpenRouter response had no choices.", retryable=True)
    message = choices[0].get("message") or {}
    text = message.get("content")
    if not text:
        raise ProviderError("OpenRouter returned an empty response.", retryable=True)
    return str(text)


def _custom_endpoint(settings: Any) -> tuple[str, dict[str, str]]:
    base = (settings.custom_llm_base_url or "").strip().rstrip("/")
    if not base:
        raise ProviderError(
            "Custom executor is not configured (missing CUSTOM_LLM_BASE_URL).",
            retryable=False,
        )
    if not base.endswith("/v1"):
        base = f"{base}/v1"
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if settings.custom_llm_api_key:
        headers["Authorization"] = f"Bearer {settings.custom_llm_api_key}"
    return f"{base}/chat/completions", headers


def call_custom(prompt: str, model: str | None = None) -> str:
    settings = get_settings()
    model = _resolve_model(
        CUSTOM_EXECUTOR, model, settings.custom_llm_model, True
    )
    url, headers = _custom_endpoint(settings)
    response = post_json(
        url,
        {
            "model": model,
            "messages": [
                {"role": "system", "content": "أكمل المهمة التالية للمستخدم. إذا كانت ناقصة فاطلب التوضيح."},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 2048,
        },
        headers=headers,
    )
    choices = response.get("choices") or []
    if not choices:
        raise ProviderError("Custom executor response had no choices.", retryable=True)
    message = choices[0].get("message") or {}
    text = message.get("content")
    if not text:
        raise ProviderError("Custom executor returned an empty response.", retryable=True)
    return str(text)


EXECUTE: dict[str, Callable[[str], str]] = {
    GEMINI_EXECUTOR: call_gemini,
    CLOUDFLARE_EXECUTOR: call_cloudflare,
    OPENROUTER_EXECUTOR: call_openrouter,
    CUSTOM_EXECUTOR: call_custom,
}


def stream_gemini(prompt: str, model: str | None = None) -> Iterator[str]:
    settings = get_settings()
    model = _resolve_model(
        GEMINI_EXECUTOR, model, settings.gemini_model, bool(settings.gemini_api_key)
    )
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:streamGenerateContent?alt=sse"
    )
    produced = False
    for chunk in stream_sse(
        url,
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
    ):
        candidates = chunk.get("candidates") or []
        if not candidates:
            continue
        parts = (candidates[0].get("content") or {}).get("parts") or []
        for part in parts:
            if isinstance(part, dict) and part.get("text"):
                produced = True
                yield str(part["text"])
    if not produced:
        raise ProviderError("Gemini stream returned no text.", retryable=True)


def stream_cloudflare(prompt: str, model: str | None = None) -> Iterator[str]:
    settings = get_settings()
    model = _resolve_model(
        CLOUDFLARE_EXECUTOR, model, settings.cloudflare_model, bool(settings.cloudflare_api_token)
    )
    produced = False
    for chunk in stream_sse(
        f"https://api.cloudflare.com/client/v4/accounts/{settings.cloudflare_account_id}/ai/run/{model}",
        {
            "messages": [
                {"role": "system", "content": "أكمل المهمة التالية للمستخدم. إذا كانت ناقصة فاطلب التوضيح."},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 2048,
            "stream": True,
        },
        headers={"Authorization": f"Bearer {settings.cloudflare_api_token}"},
    ):
        text = chunk.get("response")
        if text:
            produced = True
            yield str(text)
    if not produced:
        raise ProviderError("Cloudflare stream returned no text.", retryable=True)


def stream_openrouter(prompt: str, model: str | None = None) -> Iterator[str]:
    settings = get_settings()
    model = _resolve_model(
        OPENROUTER_EXECUTOR, model, settings.openrouter_model, bool(settings.openrouter_api_key)
    )
    if not model.endswith(":free"):
        raise ProviderError(
            f"OpenRouter model {model!r} is not a free variant; refusing to use a paid model.",
            retryable=False,
        )
    produced = False
    for chunk in stream_sse(
        "https://openrouter.ai/api/v1/chat/completions",
        {
            "model": model,
            "messages": [
                {"role": "system", "content": "أكمل المهمة التالية للمستخدم. إذا كانت ناقصة فاطلب التوضيح."},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 2048,
            "stream": True,
        },
        headers={"Authorization": f"Bearer {settings.openrouter_api_key}", "X-Title": "workshop"},
    ):
        choices = chunk.get("choices") or []
        if not choices:
            continue
        delta = (choices[0].get("delta") or {}).get("content")
        if delta:
            produced = True
            yield str(delta)
    if not produced:
        raise ProviderError("OpenRouter stream returned no text.", retryable=True)


def stream_custom(prompt: str, model: str | None = None) -> Iterator[str]:
    settings = get_settings()
    model = _resolve_model(
        CUSTOM_EXECUTOR, model, settings.custom_llm_model, True
    )
    url, headers = _custom_endpoint(settings)
    produced = False
    for chunk in stream_sse(
        url,
        {
            "model": model,
            "messages": [
                {"role": "system", "content": "أكمل المهمة التالية للمستخدم. إذا كانت ناقصة فاطلب التوضيح."},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 2048,
            "stream": True,
        },
        headers=headers,
    ):
        choices = chunk.get("choices") or []
        if not choices:
            continue
        delta = (choices[0].get("delta") or {}).get("content")
        if delta:
            produced = True
            yield str(delta)
    if not produced:
        raise ProviderError("Custom executor stream returned no text.", retryable=True)


STREAM_EXECUTORS: dict[str, Callable[..., Iterator[str]]] = {
    GEMINI_EXECUTOR: stream_gemini,
    CLOUDFLARE_EXECUTOR: stream_cloudflare,
    OPENROUTER_EXECUTOR: stream_openrouter,
    CUSTOM_EXECUTOR: stream_custom,
}
