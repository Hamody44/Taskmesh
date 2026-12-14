"""HTTP helper for provider calls with retry classification.

Never logs request bodies or authorization headers, to avoid leaking API keys
or sensitive prompts into logs.
"""
from __future__ import annotations

import email.utils
import json
from datetime import datetime, timezone
from typing import Any, Iterator

import httpx

from .redaction import redact_secrets


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None,
                 retryable: bool = False, retry_after: float | None = None,
                 quota: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable
        self.retry_after = retry_after
        self.quota = quota


def parse_retry_after(value: str | None) -> float | None:
    """Parse a Retry-After header given as seconds or an HTTP-date."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def request_json(method: str, url: str, payload: dict[str, Any] | None = None,
                 headers: dict[str, str] | None = None,
                 timeout: float = 120.0) -> dict[str, Any]:
    """Generic JSON request used by provider and connector calls.

    Never logs request bodies or authorization headers.
    """
    request_headers = {**(headers or {})}
    try:
        response = httpx.request(
            method.upper(), url, json=payload, headers=request_headers, timeout=timeout
        )
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        raise ProviderError(f"Temporary network error: {type(exc).__name__}", retryable=True) from exc
    if response.status_code >= 400:
        retryable = response.status_code in (408, 425, 429) or 500 <= response.status_code <= 599
        body = redact_secrets(response.text[:1200])
        raise ProviderError(
            f"HTTP {response.status_code} from provider: {body}",
            status_code=response.status_code,
            retryable=retryable,
            retry_after=parse_retry_after(response.headers.get("Retry-After")),
            quota=response.status_code == 429,
        )
    try:
        return response.json()
    except json.JSONDecodeError as exc:
        raise ProviderError("Provider returned invalid JSON.", retryable=True) from exc


def post_json(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None,
              timeout: float = 120.0) -> dict[str, Any]:
    request_headers = {"Content-Type": "application/json", **(headers or {})}
    try:
        response = httpx.post(url, json=payload, headers=request_headers, timeout=timeout)
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        raise ProviderError(f"Temporary network error: {type(exc).__name__}", retryable=True) from exc
    if response.status_code >= 400:
        retryable = response.status_code in (408, 425, 429) or 500 <= response.status_code <= 599
        body = redact_secrets(response.text[:1200])
        raise ProviderError(
            f"HTTP {response.status_code} from provider: {body}",
            status_code=response.status_code,
            retryable=retryable,
            retry_after=parse_retry_after(response.headers.get("Retry-After")),
            quota=response.status_code == 429,
        )
    try:
        return response.json()
    except json.JSONDecodeError as exc:
        raise ProviderError("Provider returned invalid JSON.", retryable=True) from exc


def stream_sse(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None,
               timeout: float = 120.0) -> Iterator[dict[str, Any]]:
    """POST JSON and yield parsed server-sent-event data payloads.

    Used for provider token streaming. Never logs request bodies or
    authorization headers. Any transport failure or HTTP error raises a
    retryable ProviderError so callers can fall back to the queued path.
    """
    request_headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        **(headers or {}),
    }
    try:
        with httpx.stream(
            "POST", url, json=payload, headers=request_headers, timeout=timeout
        ) as response:
            if response.status_code >= 400:
                retryable = (
                    response.status_code in (408, 425, 429)
                    or 500 <= response.status_code <= 599
                )
                body = redact_secrets(response.read().decode("utf-8", "replace")[:1200])
                raise ProviderError(
                    f"HTTP {response.status_code} from provider: {body}",
                    status_code=response.status_code,
                    retryable=retryable,
                    retry_after=parse_retry_after(response.headers.get("Retry-After")),
                    quota=response.status_code == 429,
                )
            for line in response.iter_lines():
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data:
                    continue
                if data == "[DONE]":
                    break
                try:
                    yield json.loads(data)
                except json.JSONDecodeError:
                    continue
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        raise ProviderError(
            f"Temporary network error: {type(exc).__name__}", retryable=True
        ) from exc
