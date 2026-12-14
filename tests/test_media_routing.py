"""Unit tests for media provider configuration and routing (Phase 4)."""
import pytest

from app.config import get_settings
from app.media import errors as me
from app.media.models import MediaRequest
from app.media.providers.base import ProviderCapabilities
from app.media.providers.fake import FakeMediaProvider
from app.media.routing import select_provider


def image_req(**kw):
    return MediaRequest(prompt="مدينة", **kw)


def video_req(**kw):
    return MediaRequest(media_type="video", operation="generate",
                        prompt="روبوت", output_format="mp4", **kw)


class TestAutoSelection:
    def test_auto_uses_only_compatible_available_provider(self):
        image_only = FakeMediaProvider(name="image-only", capabilities=ProviderCapabilities(
            name="image-only", supports_image_generation=True, supported_formats=("png",)))
        picked = select_provider(image_req(), providers=[image_only])
        assert picked.capabilities.name == "image-only"

    def test_auto_prefers_configured_default(self, monkeypatch):
        monkeypatch.setenv("MEDIA_IMAGE_PROVIDER", "beta")
        settings = get_settings()
        alpha = FakeMediaProvider(name="alpha")
        beta = FakeMediaProvider(name="beta")
        picked = select_provider(image_req(), settings, providers=[alpha, beta])
        assert picked.capabilities.name == "beta"

    def test_auto_skips_unavailable_default(self, monkeypatch):
        monkeypatch.setenv("MEDIA_IMAGE_PROVIDER", "down")
        monkeypatch.setenv("MEDIA_IMAGE_FALLBACK_PROVIDER", "backup")
        settings = get_settings()
        down = FakeMediaProvider(name="down", available=False)
        backup = FakeMediaProvider(name="backup")
        picked = select_provider(image_req(), settings, providers=[down, backup])
        assert picked.capabilities.name == "backup"

    def test_auto_no_fallback_unless_configured(self, monkeypatch):
        monkeypatch.setenv("MEDIA_IMAGE_PROVIDER", "down")
        settings = get_settings()
        down = FakeMediaProvider(name="down", available=False)
        other = FakeMediaProvider(name="other")
        with pytest.raises(me.UnavailableProviderError):
            select_provider(image_req(), settings, providers=[down])
        picked = select_provider(image_req(), settings, providers=[down, other])
        assert picked.capabilities.name == "other"

    def test_auto_no_compatible_provider(self):
        video_only = FakeMediaProvider(name="video-only", capabilities=ProviderCapabilities(
            name="video-only", supports_video_generation=True))
        with pytest.raises(me.UnavailableProviderError):
            select_provider(image_req(), providers=[video_only])

    def test_auto_no_providers_at_all(self):
        with pytest.raises(me.UnavailableProviderError):
            select_provider(image_req(), providers=[])


class TestExplicitSelection:
    def test_explicit_provider_respected(self):
        alpha = FakeMediaProvider(name="alpha")
        beta = FakeMediaProvider(name="beta")
        picked = select_provider(image_req(provider="beta"), providers=[alpha, beta])
        assert picked.capabilities.name == "beta"

    def test_explicit_unknown_provider(self):
        with pytest.raises(me.UnavailableProviderError):
            select_provider(image_req(provider="ghost"), providers=[FakeMediaProvider()])

    def test_explicit_unavailable_provider_not_silently_replaced(self):
        down = FakeMediaProvider(name="down", available=False)
        healthy = FakeMediaProvider(name="healthy")
        with pytest.raises(me.UnavailableProviderError):
            select_provider(image_req(provider="down"), providers=[down, healthy])

    def test_explicit_provider_unsupported_operation(self):
        image_only = FakeMediaProvider(name="image-only", capabilities=ProviderCapabilities(
            name="image-only", supports_image_generation=True, supported_formats=("png",)))
        with pytest.raises(me.UnavailableProviderError):
            select_provider(video_req(provider="image-only"), providers=[image_only])


class TestModelChecks:
    def test_invalid_model_explicit(self):
        provider = FakeMediaProvider(name="p", capabilities=ProviderCapabilities(
            name="p", supports_image_generation=True, supported_formats=("png",),
            supported_models=("m1",)))
        with pytest.raises(me.InvalidProviderModelError):
            select_provider(image_req(provider="p", model="m2"), providers=[provider])

    def test_configured_default_model_applied(self, monkeypatch):
        monkeypatch.setenv("MEDIA_IMAGE_MODEL", "fake-image-1")
        settings = get_settings()
        provider = FakeMediaProvider(name="p")
        picked = select_provider(image_req(), settings, providers=[provider])
        assert picked is provider

    def test_default_model_not_allowed(self, monkeypatch):
        monkeypatch.setenv("MEDIA_IMAGE_MODEL", "unknown-model")
        settings = get_settings()
        provider = FakeMediaProvider(name="p")
        with pytest.raises(me.UnavailableProviderError):
            select_provider(image_req(), settings, providers=[provider])

    def test_secret_like_model_rejected(self):
        provider = FakeMediaProvider(name="p")
        with pytest.raises(me.InvalidProviderModelError):
            select_provider(image_req(model="sk-abcdefabcdefabcdef"), providers=[provider])


class TestCapabilityChecks:
    def test_duration_over_provider_limit_explicit(self):
        provider = FakeMediaProvider(name="p", capabilities=ProviderCapabilities(
            name="p", supports_video_generation=True, supported_formats=("mp4",),
            max_duration_seconds=10))
        with pytest.raises(me.InvalidDurationError):
            select_provider(video_req(provider="p", duration_seconds=30),
                            providers=[provider])

    def test_duration_over_provider_limit_auto_skips(self):
        provider = FakeMediaProvider(name="p", capabilities=ProviderCapabilities(
            name="p", supports_video_generation=True, supported_formats=("mp4",),
            max_duration_seconds=10))
        with pytest.raises(me.UnavailableProviderError):
            select_provider(video_req(duration_seconds=30), providers=[provider])

    def test_format_not_supported_by_provider_explicit(self):
        provider = FakeMediaProvider(name="p", capabilities=ProviderCapabilities(
            name="p", supports_image_generation=True, supported_formats=("jpg",)))
        with pytest.raises(me.UnsupportedFormatError):
            select_provider(image_req(provider="p", output_format="png"),
                            providers=[provider])

    def test_format_not_supported_auto_skips(self):
        provider = FakeMediaProvider(name="p", capabilities=ProviderCapabilities(
            name="p", supports_image_generation=True, supported_formats=("jpg",)))
        with pytest.raises(me.UnavailableProviderError):
            select_provider(image_req(output_format="png"), providers=[provider])


class TestTimeoutConfiguration:
    def test_default_timeout(self, monkeypatch):
        monkeypatch.delenv("MEDIA_PROVIDER_TIMEOUT_SECONDS", raising=False)
        assert get_settings().media_provider_timeout_seconds == 120

    def test_configured_timeout(self, monkeypatch):
        monkeypatch.setenv("MEDIA_PROVIDER_TIMEOUT_SECONDS", "45")
        assert get_settings().media_provider_timeout_seconds == 45

    def test_invalid_timeout_raises(self, monkeypatch):
        monkeypatch.setenv("MEDIA_PROVIDER_TIMEOUT_SECONDS", "abc")
        with pytest.raises(Exception):
            get_settings()

    def test_retries_and_output_bytes_defaults(self, monkeypatch):
        monkeypatch.delenv("MEDIA_MAX_RETRIES", raising=False)
        monkeypatch.delenv("MEDIA_MAX_OUTPUT_BYTES", raising=False)
        settings = get_settings()
        assert settings.media_max_retries == 2
        assert settings.media_max_output_bytes > 0
