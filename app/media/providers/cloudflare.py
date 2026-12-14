"""Cloudflare Workers AI image-generation adapter (real provider).

Reuses the account id and API token already configured for the AI routing
(CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN). The Workers AI image call is
synchronous: the HTTP response is the image itself, so submission performs
the request and the result is cached in memory under a locally generated job
id. The token never appears in errors, logs, or returned metadata.
"""
from __future__ import annotations

import base64
import uuid
from typing import Any

import httpx

from ..errors import MediaPermanentError, MediaTemporaryError
from ..models import MediaRequest, detect_image_mime, image_extension
from ...redaction import redact_secrets
from .base import (
    ProviderCapabilities,
    ProviderDownload,
    ProviderStatus,
    ProviderSubmission,
)

DEFAULT_MODEL = "@cf/black-forest-labs/flux-1-schnell"


class CloudflareImageProvider:
    def __init__(self, settings: Any, *, transport: httpx.BaseTransport | None = None) -> None:
        self._settings = settings
        self._account_id = (settings.cloudflare_account_id or "").strip()
        self._api_token = (settings.cloudflare_api_token or "").strip()
        self._model = (getattr(settings, "media_cloudflare_image_model", "") or DEFAULT_MODEL).strip()
        self._timeout = float(getattr(settings, "media_provider_timeout_seconds", 120))
        self._transport = transport
        self._results: dict[str, bytes] = {}
        self._counter = 0

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            name="cloudflare",
            supports_image_generation=True,
            supports_reference_images=False,
            supports_cancellation=False,
            supports_progress=False,
            supported_formats=("png",),
            supported_models=(),
        )

    @property
    def available(self) -> bool:
        return bool(self._account_id) and bool(self._api_token)

    def _post(self, request: MediaRequest) -> httpx.Response:
        url = (f"https://api.cloudflare.com/client/v4/accounts/"
               f"{self._account_id}/ai/run/{self._model}")
        headers = {"Authorization": f"Bearer {self._api_token}",
                   "Accept": "image/png"}
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                return client.post(url, headers=headers,
                                   json={"prompt": request.prompt})
        except (httpx.TimeoutException, httpx.TransportError):
            raise MediaTemporaryError()

    async def generate_image(self, request: MediaRequest) -> ProviderSubmission:
        response = await _run_blocking(self._post, request)
        if response.status_code == 429 or response.status_code >= 500:
            raise MediaTemporaryError()
        if response.status_code != 200:
            raise MediaPermanentError(
                f"رفض مزوّد Cloudflare طلب توليد الصورة "
                f"(HTTP {response.status_code}): "
                + redact_secrets(response.text[:300]))
        content_type = response.headers.get("content-type", "")
        if "image/" in content_type:
            data = response.content
        else:
            data = self._decode_json_image(response)
            if data is None:
                raise MediaPermanentError("استجابة غير متوقعة من مزوّد Cloudflare")
        self._counter += 1
        job_id = f"cf-job-{self._counter}-{uuid.uuid4().hex[:8]}"
        self._results[job_id] = data
        return ProviderSubmission(provider="cloudflare", provider_job_id=job_id,
                                  status="completed")

    @staticmethod
    def _decode_json_image(response: httpx.Response) -> bytes | None:
        try:
            body = response.json()
        except ValueError:
            return None
        result = body.get("result") if isinstance(body, dict) else None
        encoded = None
        if isinstance(result, dict):
            encoded = result.get("image") or result.get("img_b64")
        elif isinstance(body, dict):
            encoded = body.get("image")
        if not encoded or not isinstance(encoded, str):
            return None
        try:
            return base64.b64decode(encoded, validate=True)
        except Exception:
            return None

    async def edit_image(self, request: MediaRequest) -> ProviderSubmission:
        raise MediaPermanentError("مزوّد Cloudflare لا يدعم تعديل الصور حالياً")

    async def generate_video(self, request: MediaRequest) -> ProviderSubmission:
        raise MediaPermanentError("مزوّد Cloudflare لا يدعم توليد الفيديو")

    async def get_status(self, provider_job_id: str) -> ProviderStatus:
        return ProviderStatus(provider="cloudflare", provider_job_id=provider_job_id,
                              status="completed" if provider_job_id in self._results
                              else "expired")

    async def cancel(self, provider_job_id: str) -> None:
        return None

    async def download_result(self, provider_job_id: str) -> ProviderDownload:
        data = self._results.pop(provider_job_id, None)
        if data is None:
            raise MediaPermanentError("انتهت صلاحية نتيجة الصورة")
        mime = detect_image_mime(data) or "image/png"
        ext = image_extension(mime) or "png"
        return ProviderDownload(
            provider="cloudflare", provider_job_id=provider_job_id, data=data,
            mime_type=mime, filename=f"{provider_job_id}.{ext}",
        )


async def _run_blocking(func, *args):
    import asyncio

    return await asyncio.to_thread(func, *args)
