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
from ...redaction import redact_secrets
from .base import (
    ProviderCapabilities,
    ProviderDownload,
    ProviderStatus,
    ProviderSubmission,
)
from .cloudflare import _run_blocking

DEFAULT_MODEL = "gemini-3.1-flash-image"
_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class GeminiImageProvider:
    def __init__(self, settings: Any, *, transport: httpx.BaseTransport | None = None) -> None:
        self._settings = settings
        self._api_key = (settings.gemini_api_key or "").strip()
        configured = (getattr(settings, "media_gemini_image_model", "") or "").strip()
        self._explicit = bool(configured)
        self._model = configured or DEFAULT_MODEL
        self._resolved_model: str | None = None
        self._timeout = float(getattr(settings, "media_provider_timeout_seconds", 120))
        self._transport = transport
        self._results: dict[str, tuple[bytes, str]] = {}
        self._counter = 0

    def _resolve_model(self) -> str:
        """The image model to call. An explicitly configured name is always
        used as-is; otherwise the account's available image models are
        discovered once from the Gemini model list, so deprecations (e.g.
        only 3.1+ models remaining) never break generation with a stale
        hard-coded name."""
        if self._explicit:
            return self._model
        if not self._resolved_model:
            self._resolved_model = self._discover_image_model() or self._model
        return self._resolved_model

    def _discover_image_model(self) -> str | None:
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                response = client.get(
                    f"{_API_BASE}", headers={"x-goog-api-key": self._api_key},
                    params={"pageSize": 200})
            if response.status_code != 200:
                return None
            names: list[str] = []
            for model in (response.json() or {}).get("models") or []:
                name = (model.get("name") or "").removeprefix("models/")
                methods = model.get("supportedGenerationMethods") or []
                if "image" in name.lower() and "generateContent" in methods:
                    names.append(name)
            if not names:
                return None
            stable = sorted((n for n in names if "preview" not in n), reverse=True)
            pool = stable or sorted(names, reverse=True)
            flash = [n for n in pool if "flash" in n]
            return (flash or pool)[0]
        except Exception:
            return None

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

    def _post(self, request: MediaRequest, model: str) -> httpx.Response:
        headers = {"x-goog-api-key": self._api_key,
                   "Content-Type": "application/json"}
        payload: dict[str, Any] = {
            "contents": [{"parts": [{"text": request.prompt}]}],
            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
        }
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                return client.post(f"{_API_BASE}/{model}:generateContent",
                                   headers=headers, json=payload)
        except (httpx.TimeoutException, httpx.TransportError):
            raise MediaTemporaryError()

    async def generate_image(self, request: MediaRequest) -> ProviderSubmission:
        model = self._resolve_model()
        response = await _run_blocking(self._post, request, model)
        if response.status_code == 404 and not self._explicit:
            self._resolved_model = None
            rediscovered = self._discover_image_model()
            if rediscovered and rediscovered != model:
                self._resolved_model = rediscovered
                response = await _run_blocking(self._post, request, rediscovered)
        if response.status_code == 429 or response.status_code >= 500:
            raise MediaTemporaryError()
        if response.status_code != 200:
            raise MediaPermanentError(
                f"رفض مزوّد Gemini طلب توليد الصورة "
                f"(HTTP {response.status_code}): "
                + redact_secrets(response.text[:300]))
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
