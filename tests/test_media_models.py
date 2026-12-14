"""Unit tests for media data contracts (Phase 2)."""
import pytest

from app.media import errors as me
from app.media.models import (
    MAX_DURATION_SECONDS,
    MediaRequest,
    MediaResult,
    expected_mime,
    validate_media_request,
    validate_media_result,
)


def owner_lookup(table):
    return lambda artifact_id: table.get(artifact_id)


class TestValidRequests:
    def test_image_generation_defaults(self):
        request = validate_media_request(MediaRequest(prompt="مدينة مستقبلية"))
        assert request.media_type == "image"
        assert request.provider == "auto"
        assert request.output_format == "png"
        assert request.aspect_ratio == "16:9"

    def test_video_generation(self):
        request = validate_media_request(MediaRequest(
            media_type="video", operation="generate", prompt="روبوت يمشي",
            output_format="mp4", duration_seconds=8, audio=False,
        ))
        assert request.duration_seconds == 8

    def test_image_edit_with_input_artifact(self):
        request = validate_media_request(
            MediaRequest(operation="edit", prompt="أزل الخلفية",
                         input_artifact_id="a-1"),
            conversation_id="c-1",
            artifact_owner=owner_lookup({"a-1": "c-1"}),
        )
        assert request.input_artifact_id == "a-1"

    def test_reference_artifacts_owned(self):
        request = validate_media_request(
            MediaRequest(prompt="بناءً على هذه", reference_artifact_ids=["r-1", "r-2"]),
            conversation_id="c-1",
            artifact_owner=owner_lookup({"r-1": "c-1", "r-2": "c-1"}),
        )
        assert len(request.reference_artifact_ids) == 2

    def test_convert_allows_empty_prompt(self):
        request = validate_media_request(
            MediaRequest(media_type="video", operation="convert", prompt="",
                         input_artifact_id=None, output_format="mp4")
        )
        assert request.prompt == ""

    def test_boundary_dimensions_and_duration(self):
        request = validate_media_request(MediaRequest(
            prompt="حدود", width=64, height=4096, duration_seconds=MAX_DURATION_SECONDS,
        ))
        assert request.width == 64 and request.height == 4096


class TestInvalidRequests:
    def test_unsupported_media_type(self):
        with pytest.raises(me.UnsupportedMediaTypeError):
            validate_media_request(MediaRequest(media_type="pdf", prompt="x"))

    def test_operation_not_allowed_for_type(self):
        with pytest.raises(me.InvalidMediaRequestError):
            validate_media_request(MediaRequest(media_type="audio", operation="edit",
                                                prompt="x", input_artifact_id="a"))

    def test_invalid_dimensions(self):
        with pytest.raises(me.InvalidDimensionsError):
            validate_media_request(MediaRequest(prompt="x", width=32))
        with pytest.raises(me.InvalidDimensionsError):
            validate_media_request(MediaRequest(prompt="x", height=5000))
        with pytest.raises(me.InvalidDimensionsError):
            validate_media_request(MediaRequest(prompt="x", width=512.5))

    def test_invalid_duration(self):
        with pytest.raises(me.InvalidDurationError):
            validate_media_request(MediaRequest(prompt="x", duration_seconds=0))
        with pytest.raises(me.InvalidDurationError):
            validate_media_request(MediaRequest(prompt="x", duration_seconds=-3))
        with pytest.raises(me.InvalidDurationError):
            validate_media_request(MediaRequest(prompt="x",
                                                duration_seconds=MAX_DURATION_SECONDS + 1))

    def test_unsupported_format(self):
        with pytest.raises(me.UnsupportedFormatError):
            validate_media_request(MediaRequest(prompt="x", output_format="gif"))
        with pytest.raises(me.UnsupportedFormatError):
            validate_media_request(MediaRequest(media_type="video", operation="generate",
                                                prompt="x", output_format="png"))

    def test_missing_input_artifact_for_edit(self):
        with pytest.raises(me.MissingArtifactError):
            validate_media_request(MediaRequest(operation="edit", prompt="x"))

    def test_missing_artifact_not_owned(self):
        with pytest.raises(me.MissingArtifactError):
            validate_media_request(
                MediaRequest(prompt="x", input_artifact_id="ghost"),
                conversation_id="c-1", artifact_owner=owner_lookup({}),
            )

    def test_unauthorized_artifact(self):
        with pytest.raises(me.UnauthorizedArtifactError):
            validate_media_request(
                MediaRequest(prompt="x", input_artifact_id="a-9"),
                conversation_id="c-1", artifact_owner=owner_lookup({"a-9": "c-2"}),
            )

    def test_metadata_too_large(self):
        with pytest.raises(me.InvalidMediaRequestError):
            validate_media_request(MediaRequest(prompt="x", metadata={"blob": "x" * 9000}))

    def test_metadata_with_secret_rejected(self):
        with pytest.raises(me.InvalidMediaRequestError):
            validate_media_request(MediaRequest(prompt="x", metadata={"api_key": "sk-abcdefabcdefabcdef"}))

    def test_bad_provider_name(self):
        with pytest.raises(me.InvalidProviderModelError):
            validate_media_request(MediaRequest(prompt="x", provider="Bad Provider!"))

    def test_bad_model(self):
        with pytest.raises(me.InvalidProviderModelError):
            validate_media_request(MediaRequest(prompt="x", model="x" * 300))

    def test_empty_prompt_for_generate(self):
        with pytest.raises(me.InvalidMediaRequestError):
            validate_media_request(MediaRequest(prompt="   "))

    def test_bad_aspect_ratio(self):
        with pytest.raises(me.InvalidMediaRequestError):
            validate_media_request(MediaRequest(prompt="x", aspect_ratio="7:11"))


class TestMediaResult:
    def test_completed_result_valid(self):
        result = validate_media_result(MediaResult(
            provider="fake", provider_job_id="job-1", status="completed",
            artifact_id="art-1", mime_type="image/png", width=1024, height=576,
        ))
        assert result.artifact_id == "art-1"

    def test_completed_requires_artifact_and_mime(self):
        with pytest.raises(me.InvalidMediaRequestError):
            validate_media_result(MediaResult(provider="fake", provider_job_id="j",
                                              status="completed"))
        with pytest.raises(me.InvalidMediaRequestError):
            validate_media_result(MediaResult(provider="fake", provider_job_id="j",
                                              status="completed", artifact_id="a"))

    def test_unknown_status(self):
        with pytest.raises(me.InvalidMediaRequestError):
            validate_media_result(MediaResult(provider="fake", provider_job_id="j",
                                              status="flying"))

    def test_bad_mime(self):
        with pytest.raises(me.InvalidMediaRequestError):
            validate_media_result(MediaResult(provider="fake", provider_job_id="j",
                                              status="completed", artifact_id="a",
                                              mime_type="not a mime"))

    def test_expected_mime_mapping(self):
        assert expected_mime("png") == "image/png"
        assert expected_mime("mp4") == "video/mp4"
        assert expected_mime("gif") is None
