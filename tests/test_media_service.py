"""Unit tests for image generation/editing through the provider abstraction
(Phase 6). All provider calls go to the deterministic fake provider; no real
external API is touched."""
import asyncio
import hashlib

import pytest

from app.config import get_settings
from app.media import artifacts as artifact_store
from app.media import errors as me
from app.media import jobs as job_store
from app.media import service
from app.media.models import MediaRequest
from app.media.providers import registry
from app.media.providers.fake import FakeMediaProvider
from app.models import MediaArtifact


@pytest.fixture(autouse=True)
def media_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path / "media"))
    registry.clear_registry()
    yield
    registry.clear_registry()


def png_bytes(width: int = 32, height: int = 16) -> bytes:
    return (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR"
            + width.to_bytes(4, "big") + height.to_bytes(4, "big")
            + b"\x08\x06\x00\x00\x00" + b"\x00" * 8)


def register(provider: FakeMediaProvider) -> FakeMediaProvider:
    registry.register_provider(provider)
    return provider


def image_request(**kw):
    return MediaRequest(prompt="مدينة مستقبلية", **kw)


class TestImageGeneration:
    def test_end_to_end_creates_artifact(self, session_factory, tmp_path):
        provider = register(FakeMediaProvider(
            result_bytes=png_bytes(1024, 576), result_mime="image/png"))
        with session_factory() as session:
            job, created = asyncio.run(service.create_image_job(
                session, image_request(output_format="png", width=1024, height=576),
                conversation_id="c-1", idempotency_key="img-1"))
            session.commit()
            assert created is True
            assert job.status == "completed"
            assert job.provider == "fake"
            assert job.provider_job_id.startswith("fake-job-")
            artifact = artifact_store.get_media_artifact(session, job.output_artifact_id)
            assert artifact is not None
            assert artifact.mime_type == "image/png"
            assert artifact.width == 1024 and artifact.height == 576
            assert artifact.sha256 == hashlib.sha256(png_bytes(1024, 576)).hexdigest()
            stored = artifact_store.read_artifact_bytes(artifact)
            assert stored == png_bytes(1024, 576)
            assert len(provider.submit_calls) == 1

    def test_duplicate_submission_does_not_resubmit(self, session_factory):
        provider = register(FakeMediaProvider(
            result_bytes=png_bytes(), result_mime="image/png"))
        with session_factory() as session:
            first, created1 = asyncio.run(service.create_image_job(
                session, image_request(), conversation_id="c-1",
                idempotency_key="same"))
            session.commit()
            second, created2 = asyncio.run(service.create_image_job(
                session, image_request(), conversation_id="c-1",
                idempotency_key="same"))
            assert created1 is True and created2 is False
            assert first.id == second.id
            assert len(provider.submit_calls) == 1

    def test_output_artifact_created_once_per_job(self, session_factory):
        register(FakeMediaProvider(result_bytes=png_bytes(), result_mime="image/png"))
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, image_request(), conversation_id="c-1",
                idempotency_key="once"))
            count = session.query(MediaArtifact).filter(
                MediaArtifact.media_job_id == job.id).count()
            assert count == 1


class TestImageEditing:
    def test_edit_preserves_original_artifact(self, session_factory, tmp_path):
        register(FakeMediaProvider(result_bytes=png_bytes(64, 64),
                                   result_mime="image/png"))
        with session_factory() as session:
            original = artifact_store.save_media_artifact(
                session, data=png_bytes(32, 32), mime_type="image/png",
                media_type="image", conversation_id="c-1")
            session.commit()
            original_sha = original.sha256

            job, _ = asyncio.run(service.create_image_job(
                session,
                image_request(operation="edit", input_artifact_id=original.id,
                              output_format="png"),
                conversation_id="c-1", idempotency_key="edit-1"))
            session.commit()
            assert job.status == "completed"
            assert job.input_artifact_id == original.id

            session.refresh(original)
            assert original.sha256 == original_sha
            output = artifact_store.get_media_artifact(session, job.output_artifact_id)
            assert output.id != original.id
            assert session.query(MediaArtifact).count() == 2

    def test_edit_requires_existing_input_artifact(self, session_factory):
        register(FakeMediaProvider(result_bytes=png_bytes(), result_mime="image/png"))
        with session_factory() as session:
            with pytest.raises(me.MissingArtifactError):
                asyncio.run(service.create_image_job(
                    session, image_request(operation="edit",
                                           input_artifact_id="ghost"),
                    conversation_id="c-1", idempotency_key="edit-2"))

    def test_edit_rejects_artifact_from_other_conversation(self, session_factory):
        register(FakeMediaProvider(result_bytes=png_bytes(), result_mime="image/png"))
        with session_factory() as session:
            foreign = artifact_store.save_media_artifact(
                session, data=png_bytes(), mime_type="image/png",
                media_type="image", conversation_id="c-other")
            session.commit()
            with pytest.raises(me.UnauthorizedArtifactError):
                asyncio.run(service.create_image_job(
                    session, image_request(operation="edit",
                                           input_artifact_id=foreign.id),
                    conversation_id="c-1", idempotency_key="edit-3"))


class TestOutputValidation:
    def test_declared_mime_mismatch_bytes_win(self, session_factory):
        register(FakeMediaProvider(result_bytes=png_bytes(), result_mime="image/jpeg"))
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, image_request(output_format="png"), conversation_id="c-1",
                idempotency_key="mime-1"))
            session.commit()
            assert job.status == "completed"
            artifact = artifact_store.get_media_artifact(session, job.output_artifact_id)
            assert artifact.mime_type == "image/png"

    def test_real_format_differs_from_requested_is_accepted(self, session_factory):
        app0 = (b"\xff\xe0" + (16).to_bytes(2, "big")
                + b"JFIF" + b"\x00" * 10)
        sof = (b"\xff\xc0" + (11).to_bytes(2, "big") + b"\x08"
               + (200).to_bytes(2, "big") + (640).to_bytes(2, "big")
               + b"\x01" + b"\x00" * 3)
        jpeg = b"\xff\xd8" + app0 + sof + b"\xff\xd9"
        register(FakeMediaProvider(result_bytes=jpeg, result_mime="image/png"))
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, image_request(output_format="png"), conversation_id="c-1",
                idempotency_key="fmt-1"))
            session.commit()
            assert job.status == "completed"
            artifact = artifact_store.get_media_artifact(session, job.output_artifact_id)
            assert artifact.mime_type == "image/jpeg"
            assert artifact.filename.endswith(".jpg")
            assert artifact.width == 640 and artifact.height == 200

    def test_non_image_bytes_fail_job(self, session_factory):
        register(FakeMediaProvider(result_bytes=b"not an image at all",
                                   result_mime="image/png"))
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, image_request(), conversation_id="c-1",
                idempotency_key="bad-1"))
            session.commit()
            assert job.status == "failed"
            assert session.query(MediaArtifact).count() == 0

    def test_oversized_output_fails_job(self, session_factory, monkeypatch):
        monkeypatch.setenv("MEDIA_MAX_OUTPUT_BYTES", "4")
        register(FakeMediaProvider(result_bytes=png_bytes(), result_mime="image/png"))
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, image_request(), conversation_id="c-1",
                idempotency_key="big-1"))
            session.commit()
            assert job.status == "failed"

    def test_png_dimensions_extracted(self, session_factory):
        register(FakeMediaProvider(result_bytes=png_bytes(800, 200),
                                   result_mime="image/png"))
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, image_request(), conversation_id="c-1",
                idempotency_key="dims-1"))
            session.commit()
            artifact = artifact_store.get_media_artifact(session, job.output_artifact_id)
            assert artifact.width == 800 and artifact.height == 200


class TestFailureModes:
    def test_temporary_error_marks_resumable(self, session_factory):
        register(FakeMediaProvider(fail_submit=me.MediaTemporaryError()))
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, image_request(), conversation_id="c-1",
                idempotency_key="temp-1"))
            session.commit()
            assert job.status == "resumable"
            assert job.error_code == "provider_temporary_error"

    def test_permanent_error_marks_failed(self, session_factory):
        register(FakeMediaProvider(fail_submit=me.MediaPermanentError()))
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, image_request(), conversation_id="c-1",
                idempotency_key="perm-1"))
            session.commit()
            assert job.status == "failed"
            assert job.provider_job_id is None

    def test_provider_unavailable_fails_job(self, session_factory):
        register(FakeMediaProvider(available=False))
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, image_request(), conversation_id="c-1",
                idempotency_key="unav-1"))
            session.commit()
            assert job.status == "failed"
