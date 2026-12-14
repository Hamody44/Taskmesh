"""Recovery, retry, and duplicate-prevention tests for MediaJobs (Phase 12).
All provider calls hit the deterministic fake provider."""
import asyncio

import pytest

from app.config import get_settings
from app.media import artifacts as artifact_store
from app.media import errors as me
from app.media import jobs as job_store
from app.media import recovery, service
from app.media.models import MediaRequest
from app.media.providers import registry
from app.media.providers.fake import FakeMediaProvider


@pytest.fixture(autouse=True)
def media_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path / "media"))
    registry.clear_registry()
    yield
    registry.clear_registry()


def png_bytes() -> bytes:
    return (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR"
            + (32).to_bytes(4, "big") + (16).to_bytes(4, "big")
            + b"\x08\x06\x00\x00\x00" + b"\x00" * 8)


class TestCrashAfterArtifact:
    def test_processing_job_with_existing_artifact_is_completed(self, session_factory):
        provider = FakeMediaProvider(result_bytes=png_bytes(), result_mime="image/png")
        registry.register_provider(provider)
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, MediaRequest(prompt="مدينة"), conversation_id="c-1",
                idempotency_key="rec-1"))
            session.commit()
            artifact_id = job.output_artifact_id
            assert artifact_id is not None
            job.status = "processing"
            session.commit()
            count_before = session.query(type(job)).count()

            stats = recovery.recover_media_jobs(session)
            session.commit()
            session.refresh(job)
            assert stats["recovered_artifact"] == 1
            assert job.status == "completed"
            assert job.output_artifact_id == artifact_id
            assert session.query(type(job)).count() == count_before

    def test_recovery_never_duplicates_artifact(self, session_factory):
        provider = FakeMediaProvider(result_bytes=png_bytes(), result_mime="image/png")
        registry.register_provider(provider)
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, MediaRequest(prompt="مدينة"), conversation_id="c-1",
                idempotency_key="rec-2"))
            session.commit()
            assert job.output_artifact_id is not None
            job.status = "processing"
            session.commit()
            recovery.recover_media_jobs(session)
            recovery.recover_media_jobs(session)
            session.commit()
            session.refresh(job)
            from app.models import MediaArtifact
            assert job.status == "completed"
            assert session.query(MediaArtifact).count() == 1


class TestStalledJobs:
    def test_stuck_created_job_becomes_resumable(self, session_factory):
        registry.register_provider(FakeMediaProvider(fail_submit=me.MediaPermanentError()))
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, MediaRequest(prompt="مدينة"), conversation_id="c-1",
                idempotency_key="stall-1"))
            session.commit()
            assert job.status == "failed"

            job.status = "created"
            job.error_code = None
            job.created_at = 1.0
            session.commit()
            stats = recovery.recover_media_jobs(session)
            session.commit()
            session.refresh(job)
            assert stats["stalled_to_resumable"] == 1
            assert job.status == "resumable"

    def test_retry_of_stalled_job_resubmits(self, session_factory):
        registry.register_provider(FakeMediaProvider(fail_submit=me.MediaPermanentError()))
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, MediaRequest(prompt="مدينة"), conversation_id="c-1",
                idempotency_key="stall-2"))
            job.status = "created"
            job.created_at = 1.0
            session.commit()
            job_id = job.id
            recovery.recover_media_jobs(session)
            session.commit()

        healthy = FakeMediaProvider(result_bytes=png_bytes(), result_mime="image/png")
        registry.clear_registry()
        registry.register_provider(healthy)
        with session_factory() as session:
            job = job_store.get_media_job(session, job_id)
            retried = asyncio.run(service.retry_media_job(session, job))
            session.commit()
            session.refresh(retried)
            assert retried.status == "completed"
            assert len(healthy.submit_calls) == 1

    def test_recent_created_job_not_touched(self, session_factory):
        with session_factory() as session:
            job, _ = job_store.create_media_job(
                session, MediaRequest(prompt="x"), conversation_id="c-1",
                idempotency_key="stall-3")
            session.commit()
            stats = recovery.recover_media_jobs(session)
            session.commit()
            session.refresh(job)
            assert stats["stalled_to_resumable"] == 0
            assert job.status == "created"


class TestRetryIdempotency:
    def test_resumable_with_provider_job_resumes_not_resubmits(self, session_factory):
        provider = FakeMediaProvider(poll_count_to_complete=50)
        registry.register_provider(provider)
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, MediaRequest(prompt="مدينة"), conversation_id="c-1",
                idempotency_key="res-1"))
            session.commit()
            job_id = job.id
            assert job.status in ("submitted", "resumable")
            job.status = "resumable"
            session.commit()

            retries = [asyncio.run(service.retry_media_job(session, job))
                       for _ in range(2)]
            session.commit()
            session.refresh(job)
            assert job.status == "submitted"
            assert all(r.id == job_id for r in retries)
            assert len(provider.submit_calls) == 1

    def test_duplicate_retry_after_reset_is_noop(self, session_factory):
        provider = FakeMediaProvider(result_bytes=png_bytes(), result_mime="image/png")
        registry.register_provider(provider)
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, MediaRequest(prompt="مدينة"), conversation_id="c-1",
                idempotency_key="dup-retry"))
            session.commit()
            job.status = "failed"
            job.error_code = "media_error"
            session.commit()
            asyncio.run(service.retry_media_job(session, job))
            session.commit()
            session.refresh(job)
            submits_after_first = len(provider.submit_calls)
            assert submits_after_first == 2  # 1 initial + 1 retry
            asyncio.run(service.retry_media_job(session, job))
            session.commit()
            assert len(provider.submit_calls) == submits_after_first

    def test_completed_job_not_retried(self, session_factory):
        provider = FakeMediaProvider(result_bytes=png_bytes(), result_mime="image/png")
        registry.register_provider(provider)
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, MediaRequest(prompt="مدينة"), conversation_id="c-1",
                idempotency_key="done-1"))
            session.commit()
            session.refresh(job)
            assert job.status == "completed"
            result = asyncio.run(service.retry_media_job(session, job))
            assert result.status == "completed"
            assert len(provider.submit_calls) == 1

    def test_reset_preserves_attempt_history(self, session_factory):
        with session_factory() as session:
            job, _ = job_store.create_media_job(
                session, MediaRequest(prompt="x"), conversation_id="c-1",
                idempotency_key="att-1")
            job_store.mark_submitted(job, provider="fake", provider_job_id="pj-1")
            job_store.mark_failed(job, error_code="x")
            attempts_before = job.attempt_number
            assert job_store.reset_for_retry(job) is True
            assert job.attempt_number == attempts_before
            assert job.status == "created"


class TestArtifactOverwriteProtection:
    def test_old_attempt_cannot_overwrite_newer_artifact(self, session_factory):
        with session_factory() as session:
            job, _ = job_store.create_media_job(
                session, MediaRequest(prompt="x"), conversation_id="c-1",
                idempotency_key="ow-1")
            job_store.mark_submitted(job, provider="fake", provider_job_id="pj-1")
            first = artifact_store.save_media_artifact(
                session, data=png_bytes(), mime_type="image/png",
                media_type="image", conversation_id="c-1", media_job_id=job.id)
            second = artifact_store.save_media_artifact(
                session, data=png_bytes(), mime_type="image/png",
                media_type="image", conversation_id="c-1", media_job_id=job.id)
            assert second.id == first.id
            session.commit()
            from app.models import MediaArtifact
            assert session.query(MediaArtifact).filter(
                MediaArtifact.media_job_id == job.id).count() == 1
