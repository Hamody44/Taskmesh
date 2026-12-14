"""Google Gemini image-generation adapter (real provider).

Reuses the GEMINI_API_KEY already configured for the AI routing. The API key
is sent in the x-goog-api-key header (never in the URL, so it cannot leak
into logs). Image generation is synchronous: the response carries the image
inline as base64. Model names change over time — the default here can be
overridden with MEDIA_GEMINI_IMAGE_MODEL (verify the current name in Google
AI Studio when wiring this up).
"""
from __future__ import annotations

import base64
import time
import uuid
from typing import Any

import httpx

from ..errors import MediaPermanentError, MediaTemporaryError
from ..models import MediaRequest, detect_image_mime, image_extension
from .base import (
    ProviderCapabilities,
    ProviderDownload,
    ProviderStatus,
    ProviderSubmission,
)
from .cloudflare import _run_blocking

DEFAULT_MODEL = "gemini-2.0-flash-preview-image-generation"
_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class GeminiImageProvider:
    def __init__(self, settings: Any, *, transport: httpx.BaseTransport | None = None) -> None:
        self._settings = settings
        self._api_key = (settings.gemini_api_key or "").strip()
        self._model = (getattr(settings, "media_gemini_image_model", "") or DEFAULT_MODEL).strip()
        self._timeout = float(getattr(settings, "media_provider_timeout_seconds", 120))
        self._transport = transport
        self._results: dict[str, tuple[bytes, str]] = {}
        self._counter = 0

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            name="gemini",
            supports_image_generation=True,
            supports_reference_images=True,
            supports_cancellation=False,
            supports_progress=False,
            supported_formats=("png",),
            supported_models=(),
        )

    @property
    def available(self) -> bool:
        return bool(self._api_key)

    def _post(self, request: MediaRequest) -> httpx.Response:
        headers = {"x-goog-api-key": self._api_key,
                   "Content-Type": "application/json"}
        payload: dict[str, Any] = {
            "contents": [{"parts": [{"text": request.prompt}]}],
            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
        }
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                return client.post(f"{_API_BASE}/{self._model}:generateContent",
                                   headers=headers, json=payload)
        except (httpx.TimeoutException, httpx.TransportError):
            raise MediaTemporaryError()

    async def generate_image(self, request: MediaRequest) -> ProviderSubmission:
        response = await _run_blocking(self._post, request)
        if response.status_code == 429 or response.status_code >= 500:
            raise MediaTemporaryError()
        if response.status_code != 200:
            raise MediaPermanentError("رفض مزوّد Gemini طلب توليد الصورة")
        try:
            body = response.json()
        except ValueError as exc:
            raise MediaPermanentError("استجابة غير متوقعة من مزوّد Gemini") from exc
        image = self._extract_image(body)
        if image is None:
            raise MediaPermanentError("لم يُرجع مزوّد Gemini أي صورة")
        data, mime = image
        self._counter += 1
        job_id = f"gm-job-{self._counter}-{uuid.uuid4().hex[:8]}"
        self._results[job_id] = (data, mime)
        return ProviderSubmission(provider="gemini", provider_job_id=job_id,
                                  status="completed")

    @staticmethod
    def _extract_image(body: dict) -> tuple[bytes, str] | None:
        for candidate in (body.get("candidates") or []):
            for part in ((candidate.get("content") or {}).get("parts") or []):
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    try:
                        data = base64.b64decode(inline["data"], validate=True)
                    except Exception:
                        continue
                    mime = inline.get("mimeType") or inline.get("mime_type") or "image/png"
                    return data, mime
        return None

    async def edit_image(self, request: MediaRequest) -> ProviderSubmission:
        raise MediaPermanentError("تعديل الصور عبر Gemini غير مفعّل حالياً")

    async def generate_video(self, request: MediaRequest) -> ProviderSubmission:
        raise MediaPermanentError("مزوّد Gemini لا يدعم توليد الفيديو")

    async def get_status(self, provider_job_id: str) -> ProviderStatus:
        return ProviderStatus(provider="gemini", provider_job_id=provider_job_id,
                              status="completed" if provider_job_id in self._results
                              else "expired")

    async def cancel(self, provider_job_id: str) -> None:
        return None

    async def download_result(self, provider_job_id: str) -> ProviderDownload:
        cached = self._results.pop(provider_job_id, None)
        if cached is None:
            raise MediaPermanentError("انتهت صلاحية نتيجة الصورة")
        data, declared = cached
        mime = detect_image_mime(data) or declared
        ext = image_extension(mime) or "png"
        return ProviderDownload(
            provider="gemini", provider_job_id=provider_job_id, data=data,
            mime_type=mime, filename=f"{provider_job_id}.{ext}",
        )
