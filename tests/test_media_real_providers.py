"""Unit tests for real media providers (Cloudflare + Gemini).

No real network calls: every HTTP interaction goes through
httpx.MockTransport injected via the provider's ``transport`` kwarg.
"""
import asyncio
import base64
import json
from types import SimpleNamespace

import httpx
import pytest

from app.media import errors as me
from app.media.bootstrap import register_configured_providers
from app.media.models import MediaRequest
from app.media.providers import registry
from app.media.providers.cloudflare import CloudflareImageProvider
from app.media.providers.gemini import DEFAULT_MODEL, GeminiImageProvider


def provider_settings(**overrides):
    base = dict(
        cloudflare_account_id="acct-123",
        cloudflare_api_token="cf-token",
        gemini_api_key="gm-key",
        media_cloudflare_image_model="",
        media_gemini_image_model="",
        media_provider_timeout_seconds=10,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def image_request(**overrides):
    return MediaRequest(prompt="مدينة مستقبلية", **overrides)


@pytest.fixture(autouse=True)
def clean_registry():
    registry.clear_registry()
    yield
    registry.clear_registry()


class TestBootstrapGating:
    def test_disabled_by_default_registers_nothing(self, monkeypatch):
        monkeypatch.delenv("MEDIA_ENABLE_CLOUDFLARE", raising=False)
        monkeypatch.delenv("MEDIA_ENABLE_GEMINI", raising=False)
        registered = register_configured_providers()
        assert registered == []
        assert registry.list_providers() == []

    def test_flag_enables_cloudflare_when_credentials_exist(self, monkeypatch):
        monkeypatch.setenv("MEDIA_ENABLE_CLOUDFLARE", "true")
        monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct")
        monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok")
        monkeypatch.delenv("MEDIA_ENABLE_GEMINI", raising=False)
        registered = register_configured_providers()
        assert registered == ["cloudflare"]
        assert registry.get_provider("cloudflare") is not None

    def test_flag_without_credentials_registers_nothing(self, monkeypatch):
        monkeypatch.setenv("MEDIA_ENABLE_CLOUDFLARE", "true")
        monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)
        monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
        registered = register_configured_providers()
        assert registered == []

    def test_register_twice_does_not_duplicate(self, monkeypatch):
        monkeypatch.setenv("MEDIA_ENABLE_CLOUDFLARE", "true")
        monkeypatch.setenv("MEDIA_ENABLE_GEMINI", "true")
        monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct")
        monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok")
        monkeypatch.setenv("GEMINI_API_KEY", "key")
        register_configured_providers()
        register_configured_providers()
        names = [p.capabilities.name for p in registry.list_providers()]
        assert names.count("cloudflare") == 1
        assert names.count("gemini") == 1


class TestCloudflareProvider:
    def test_unavailable_without_credentials(self):
        provider = CloudflareImageProvider(provider_settings(
            cloudflare_account_id="", cloudflare_api_token=""))
        assert provider.available is False

    def test_successful_generation_roundtrip(self):
        png = b"\x89PNG-fake-image-bytes"

        def handler(request: httpx.Request) -> httpx.Response:
            assert "/ai/run/@cf/black-forest-labs/flux-1-schnell" in str(request.url)
            assert request.headers["Authorization"] == "Bearer cf-token"
            body = json.loads(request.content)
            assert body["prompt"] == "مدينة مستقبلية"
            return httpx.Response(200, content=png,
                                  headers={"content-type": "image/png"})

        provider = CloudflareImageProvider(
            provider_settings(), transport=httpx.MockTransport(handler))
        sub = asyncio.run(provider.generate_image(image_request()))
        assert sub.provider == "cloudflare"
        assert sub.provider_job_id.startswith("cf-job-")
        status = asyncio.run(provider.get_status(sub.provider_job_id))
        assert status.status == "completed"
        download = asyncio.run(provider.download_result(sub.provider_job_id))
        assert download.data == png
        assert download.mime_type == "image/png"
        assert "cf-token" not in repr(download)

    def test_json_base64_response_is_decoded(self):
        encoded = base64.b64encode(b"JSON-wrapped-png").decode()

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.headers["accept"] == "image/png"
            return httpx.Response(200, json={"result": {"image": encoded}})

        provider = CloudflareImageProvider(
            provider_settings(), transport=httpx.MockTransport(handler))
        sub = asyncio.run(provider.generate_image(image_request()))
        download = asyncio.run(provider.download_result(sub.provider_job_id))
        assert download.data == b"JSON-wrapped-png"
        assert download.mime_type == "image/png"

    def test_json_without_image_is_permanent(self):
        provider = CloudflareImageProvider(
            provider_settings(),
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"result": {}})))
        with pytest.raises(me.MediaPermanentError):
            asyncio.run(provider.generate_image(image_request()))

    def test_download_detects_real_format_from_bytes(self):
        jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 20

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=jpeg,
                                  headers={"content-type": "image/jpeg"})

        provider = CloudflareImageProvider(
            provider_settings(), transport=httpx.MockTransport(handler))
        sub = asyncio.run(provider.generate_image(image_request()))
        download = asyncio.run(provider.download_result(sub.provider_job_id))
        assert download.mime_type == "image/jpeg"
        assert download.filename.endswith(".jpg")

    def test_rate_limit_is_temporary(self):
        provider = CloudflareImageProvider(
            provider_settings(),
            transport=httpx.MockTransport(lambda r: httpx.Response(429)))
        with pytest.raises(me.MediaTemporaryError):
            asyncio.run(provider.generate_image(image_request()))

    def test_server_error_is_temporary(self):
        provider = CloudflareImageProvider(
            provider_settings(),
            transport=httpx.MockTransport(lambda r: httpx.Response(500)))
        with pytest.raises(me.MediaTemporaryError):
            asyncio.run(provider.generate_image(image_request()))

    def test_bad_request_is_permanent(self):
        provider = CloudflareImageProvider(
            provider_settings(),
            transport=httpx.MockTransport(lambda r: httpx.Response(400)))
        with pytest.raises(me.MediaPermanentError):
            asyncio.run(provider.generate_image(image_request()))

    def test_non_image_response_is_permanent(self):
        provider = CloudflareImageProvider(
            provider_settings(),
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, content=b"oops",
                                         headers={"content-type": "text/html"})))
        with pytest.raises(me.MediaPermanentError):
            asyncio.run(provider.generate_image(image_request()))

    def test_edit_and_video_unsupported(self):
        provider = CloudflareImageProvider(provider_settings())
        with pytest.raises(me.MediaPermanentError):
            asyncio.run(provider.edit_image(image_request()))
        with pytest.raises(me.MediaPermanentError):
            asyncio.run(provider.generate_video(image_request()))

    def test_download_unknown_job_is_permanent(self):
        provider = CloudflareImageProvider(provider_settings())
        with pytest.raises(me.MediaPermanentError):
            asyncio.run(provider.download_result("cf-job-missing"))


class TestGeminiProvider:
    def _ok_response(self) -> httpx.Response:
        payload = {
            "candidates": [{
                "content": {"parts": [
                    {"text": "تم!"},
                    {"inlineData": {
                        "mimeType": "image/png",
                        "data": base64.b64encode(b"GEMINI-png-bytes").decode(),
                    }},
                ]},
            }],
        }
        return httpx.Response(200, json=payload)

    def test_unavailable_without_key(self):
        provider = GeminiImageProvider(provider_settings(gemini_api_key=""))
        assert provider.available is False

    def test_successful_generation_extracts_inline_image(self):
        def handler(request: httpx.Request) -> httpx.Response:
            assert DEFAULT_MODEL in str(request.url)
            assert request.headers["x-goog-api-key"] == "gm-key"
            assert "key=" not in str(request.url)
            return self._ok_response()

        provider = GeminiImageProvider(
            provider_settings(), transport=httpx.MockTransport(handler))
        sub = asyncio.run(provider.generate_image(image_request()))
        assert sub.provider == "gemini"
        assert sub.provider_job_id.startswith("gm-job-")
        download = asyncio.run(provider.download_result(sub.provider_job_id))
        assert download.data == b"GEMINI-png-bytes"
        assert download.mime_type == "image/png"
        assert "gm-key" not in repr(download)

    def test_response_without_image_is_permanent(self):
        provider = GeminiImageProvider(
            provider_settings(),
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"candidates": []})))
        with pytest.raises(me.MediaPermanentError):
            asyncio.run(provider.generate_image(image_request()))

    def test_rate_limit_is_temporary(self):
        provider = GeminiImageProvider(
            provider_settings(),
            transport=httpx.MockTransport(lambda r: httpx.Response(429)))
        with pytest.raises(me.MediaTemporaryError):
            asyncio.run(provider.generate_image(image_request()))

    def test_server_error_is_temporary(self):
        provider = GeminiImageProvider(
            provider_settings(),
            transport=httpx.MockTransport(lambda r: httpx.Response(503)))
        with pytest.raises(me.MediaTemporaryError):
            asyncio.run(provider.generate_image(image_request()))

    def test_bad_request_is_permanent(self):
        provider = GeminiImageProvider(
            provider_settings(),
            transport=httpx.MockTransport(lambda r: httpx.Response(400)))
        with pytest.raises(me.MediaPermanentError):
            asyncio.run(provider.generate_image(image_request()))


class TestProviderErrorDetails:
    def test_gemini_rejection_includes_http_and_body(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                404, json={"error": {"message": "model not found"}})

        provider = GeminiImageProvider(
            provider_settings(), transport=httpx.MockTransport(handler))
        with pytest.raises(me.MediaPermanentError) as excinfo:
            asyncio.run(provider.generate_image(image_request()))
        message = str(excinfo.value)
        assert "HTTP 404" in message
        assert "model not found" in message
        assert "gm-key" not in message

    def test_cloudflare_rejection_includes_http_and_body(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                400, json={"errors": [{"message": "invalid prompt"}]})

        provider = CloudflareImageProvider(
            provider_settings(), transport=httpx.MockTransport(handler))
        with pytest.raises(me.MediaPermanentError) as excinfo:
            asyncio.run(provider.generate_image(image_request()))
        message = str(excinfo.value)
        assert "HTTP 400" in message
        assert "invalid prompt" in message
        assert "cf-token" not in message


class TestGeminiModelDiscovery:
    def test_discovers_available_image_model(self):
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            if request.url.path.endswith("/models"):
                return httpx.Response(200, json={"models": [
                    {"name": "models/gemini-2.0-flash-image-preview",
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.1-flash-image",
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3-pro-text",
                     "supportedGenerationMethods": ["generateContent"]},
                ]})
            assert request.method == "POST"
            payload = {"candidates": [{"content": {"parts": [{"inlineData": {
                "mimeType": "image/png",
                "data": base64.b64encode(b"GEMINI-png-bytes").decode(),
            }}]}}]}
            return httpx.Response(200, json=payload)

        provider = GeminiImageProvider(
            provider_settings(), transport=httpx.MockTransport(handler))
        sub = asyncio.run(provider.generate_image(image_request()))
        assert sub.status == "completed"
        assert any("gemini-3.1-flash-image:generateContent" in c for c in calls)
        assert not any("gemini-3-pro-text" in c for c in calls)

    def test_404_redisCOVERS_and_retries(self, monkeypatch):
        monkeypatch.setattr("app.media.providers.gemini.DEFAULT_MODEL",
                            "gemini-2.0-flash-image")
        attempts: list[str] = []
        gets: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/models"):
                gets.append(1)
                if len(gets) == 1:
                    return httpx.Response(503)
                return httpx.Response(200, json={"models": [
                    {"name": "models/gemini-3.1-flash-image",
                     "supportedGenerationMethods": ["generateContent"]},
                ]})
            attempts.append(str(request.url))
            if len(attempts) == 1:
                return httpx.Response(404, json={"error": {"message": "not found"}})
            payload = {"candidates": [{"content": {"parts": [{"inlineData": {
                "mimeType": "image/png",
                "data": base64.b64encode(b"GEMINI-png-bytes").decode(),
            }}]}}]}
            return httpx.Response(200, json=payload)

        provider = GeminiImageProvider(
            provider_settings(), transport=httpx.MockTransport(handler))
        sub = asyncio.run(provider.generate_image(image_request()))
        assert sub.status == "completed"
        assert len(attempts) == 2
        assert "gemini-2.0-flash-image:generateContent" in attempts[0]
        assert "gemini-3.1-flash-image:generateContent" in attempts[1]

    def test_explicit_model_is_never_rediscovered(self):
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "POST"
            return httpx.Response(404, json={"error": {"message": "nope"}})

        provider = GeminiImageProvider(
            provider_settings(media_gemini_image_model="gemini-3.1-flash-image"),
            transport=httpx.MockTransport(handler))
        with pytest.raises(me.MediaPermanentError) as excinfo:
            asyncio.run(provider.generate_image(image_request()))
        assert "HTTP 404" in str(excinfo.value)
