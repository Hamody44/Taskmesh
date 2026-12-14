"""Unit tests for the media provider abstraction (Phase 3)."""
import asyncio

import pytest

from app.media import errors as me
from app.media.models import MediaRequest
from app.media.providers.base import (
    ProviderCapabilities,
    safe_metadata,
    supports_operation,
)
from app.media.providers.fake import FakeMediaProvider
from app.media.providers import registry


def image_request(**overrides):
    return MediaRequest(prompt="مدينة مستقبلية", **overrides)


class TestProviderInterface:
    def test_capabilities_are_explicit(self):
        caps = FakeMediaProvider().capabilities
        assert caps.supports_image_generation is True
        assert caps.supports_video_audio is False
        assert "png" in caps.supported_formats

    def test_generate_image_submission_preserves_job_id(self):
        provider = FakeMediaProvider()
        submission = asyncio.run(provider.generate_image(image_request()))
        assert submission.provider == "fake"
        assert submission.provider_job_id.startswith("fake-job-")
        assert submission.submitted is True

    def test_poll_lifecycle_processing_then_completed(self):
        provider = FakeMediaProvider(poll_count_to_complete=2)
        sub = asyncio.run(provider.generate_image(image_request()))
        first = asyncio.run(provider.get_status(sub.provider_job_id))
        assert first.status == "processing"
        second = asyncio.run(provider.get_status(sub.provider_job_id))
        assert second.status == "completed"
        assert second.progress == 100.0

    def test_download_returns_normalized_object(self):
        provider = FakeMediaProvider()
        sub = asyncio.run(provider.generate_image(image_request(output_format="png")))
        asyncio.run(provider.get_status(sub.provider_job_id))
        download = asyncio.run(provider.download_result(sub.provider_job_id))
        assert download.mime_type == "image/png"
        assert download.data.startswith(b"FAKE-png-")
        assert download.width == 1024

    def test_cancel_marks_job_cancelled(self):
        provider = FakeMediaProvider(poll_count_to_complete=5)
        sub = asyncio.run(provider.generate_image(image_request()))
        asyncio.run(provider.cancel(sub.provider_job_id))
        status = asyncio.run(provider.get_status(sub.provider_job_id))
        assert status.status == "cancelled"
        assert sub.provider_job_id in provider.cancelled

    def test_unknown_job_reports_expired(self):
        provider = FakeMediaProvider()
        status = asyncio.run(provider.get_status("ghost"))
        assert status.status == "expired"

    def test_temporary_vs_permanent_errors(self):
        temp = FakeMediaProvider(fail_submit=me.MediaTemporaryError())
        with pytest.raises(me.MediaTemporaryError):
            asyncio.run(temp.generate_image(image_request()))
        perm = FakeMediaProvider(fail_submit=me.MediaPermanentError())
        with pytest.raises(me.MediaPermanentError):
            asyncio.run(perm.generate_image(image_request()))

    def test_download_failure_distinguishable(self):
        provider = FakeMediaProvider(fail_download=me.MediaTemporaryError())
        sub = asyncio.run(provider.generate_image(image_request()))
        with pytest.raises(me.MediaTemporaryError):
            asyncio.run(provider.download_result(sub.provider_job_id))

    def test_availability_flag(self):
        assert FakeMediaProvider(available=False).available is False


class TestCapabilityHelpers:
    def test_supports_operation(self):
        caps = FakeMediaProvider().capabilities
        assert supports_operation(caps, "image", "generate") is True
        assert supports_operation(caps, "image", "edit") is True
        assert supports_operation(caps, "video", "generate") is True
        assert supports_operation(caps, "video", "edit") is False

    def test_custom_capabilities(self):
        caps = ProviderCapabilities(name="image-only", supports_image_generation=True,
                                    supported_formats=("png",))
        assert supports_operation(caps, "video", "generate") is False

    def test_safe_metadata_drops_secret_entries(self):
        cleaned = safe_metadata({"model": "fake-image-1",
                                 "authorization": "Bearer abc",
                                 "api_key": "sk-abcdefabcdefabcdef"})
        assert cleaned == {"model": "fake-image-1"}


class TestRegistry:
    def setup_method(self):
        registry.clear_registry()

    def teardown_method(self):
        registry.clear_registry()

    def test_register_and_get(self):
        provider = FakeMediaProvider(name="alpha")
        registry.register_provider(provider)
        assert registry.get_provider("alpha") is provider
        assert registry.get_provider("missing") is None

    def test_list_providers(self):
        registry.register_provider(FakeMediaProvider(name="a"))
        registry.register_provider(FakeMediaProvider(name="b"))
        names = {p.capabilities.name for p in registry.list_providers()}
        assert names == {"a", "b"}

    def test_register_overwrites_same_name(self):
        registry.register_provider(FakeMediaProvider(name="dup"))
        replacement = FakeMediaProvider(name="dup")
        registry.register_provider(replacement)
        assert registry.get_provider("dup") is replacement
