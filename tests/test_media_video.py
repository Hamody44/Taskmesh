"""Unit tests for asynchronous video generation (Phase 7). All provider
calls hit the deterministic fake provider; no real external API is used."""
import asyncio

import pytest

from app.config import get_settings
from app.media import artifacts as artifact_store
from app.media import errors as me
from app.media import video
from app.media.models import MediaRequest
from app.media.providers import registry
from app.media.providers.base import ProviderCapabilities
from app.media.providers.fake import FakeMediaProvider
from app.models import MediaJob


@pytest.fixture(autouse=True)
def media_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path / "media"))
    registry.clear_registry()
    yield
    registry.clear_registry()


def mp4_bytes(size: int = 64) -> bytes:
    return b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * size


def video_request(**kw):
    return MediaRequest(media_type="video", operation="generate", prompt="روبوت يمشي",
                        output_format="mp4", duration_seconds=5, **kw)


class TestAsyncSubmission:
    def test_submit_returns_immediately_with_job_id(self, session_factory):
        provider = FakeMediaProvider(poll_count_to_complete=50)
        registry.register_provider(provider)
        with session_factory() as session:
            job, created = asyncio.run(video.create_video_job(
                session, video_request(), conversation_id="c-1",
                idempotency_key="vid-1"))
            session.commit()
            assert created is True
            assert job.status == "submitted"
            assert job.provider == "fake"
            assert job.provider_job_id is not None
            assert job.output_artifact_id is None
            assert len(provider.submit_calls) == 1

    def test_duplicate_video_submission_idempotent(self, session_factory):
        registry.register_provider(FakeMediaProvider(poll_count_to_complete=50))
        with session_factory() as session:
            first, created1 = asyncio.run(video.create_video_job(
                session, video_request(), conversation_id="c-1",
                idempotency_key="vid-1"))
            session.commit()
            second, created2 = asyncio.run(video.create_video_job(
                session, video_request(), conversation_id="c-1",
                idempotency_key="vid-1"))
            assert created1 is True and created2 is False
            assert first.id == second.id

    def test_temporary_submit_error_marks_resumable(self, session_factory):
        registry.register_provider(FakeMediaProvider(fail_submit=me.MediaTemporaryError()))
        with session_factory() as session:
            job, _ = asyncio.run(video.create_video_job(
                session, video_request(), conversation_id="c-1",
                idempotency_key="vid-t"))
            session.commit()
            assert job.status == "resumable"
            assert job.provider_job_id is None


class TestPolling:
    def _submitted_job(self, session, provider):
        registry.register_provider(provider)
        job, _ = asyncio.run(video.create_video_job(
            session, video_request(), conversation_id="c-1",
            idempotency_key="poll-key"))
        session.commit()
        return job

    def test_poll_progresses_to_completed_with_artifact(self, session_factory):
        provider = FakeMediaProvider(poll_count_to_complete=3,
                                     result_bytes=mp4_bytes(),
                                     result_mime="video/mp4")
        with session_factory() as session:
            job = self._submitted_job(session, provider)
            statuses = []
            for _ in range(5):
                session.refresh(job)
                asyncio.run(video.poll_media_job(session, job))
                session.commit()
                statuses.append(job.status)
            assert statuses[0] == "processing"
            assert statuses[-1] == "completed"
            artifact = artifact_store.get_media_artifact(session, job.output_artifact_id)
            assert artifact is not None
            assert artifact.media_type == "video"
            assert artifact.mime_type == "video/mp4"
            assert artifact.size == len(mp4_bytes())
            stored = artifact_store.read_artifact_bytes(artifact)
            assert stored == mp4_bytes()

    def test_no_invented_progress(self, session_factory):
        provider = FakeMediaProvider(poll_count_to_complete=10,
                                     result_bytes=mp4_bytes(),
                                     result_mime="video/mp4")
        with session_factory() as session:
            job = self._submitted_job(session, provider)
            asyncio.run(video.poll_media_job(session, job))
            session.commit()
            session.refresh(job)
            assert job.status == "processing"
            assert job.progress is None

    def test_provider_failure_during_poll(self, session_factory):
        provider = FakeMediaProvider(poll_count_to_complete=1)
        with session_factory() as session:
            job = self._submitted_job(session, provider)
            provider.fail_status = me.MediaPermanentError("غير مدعوم")
            asyncio.run(video.poll_media_job(session, job))
            session.commit()
            session.refresh(job)
            assert job.status == "failed"
            assert job.error_code in ("provider_error", "media_error")

    def test_poll_terminal_job_is_noop(self, session_factory):
        provider = FakeMediaProvider(poll_count_to_complete=1,
                                     result_bytes=mp4_bytes(),
                                     result_mime="video/mp4")
        with session_factory() as session:
            job = self._submitted_job(session, provider)
            asyncio.run(video.poll_media_job(session, job))
            session.commit()
            session.refresh(job)
            assert job.status == "completed"
            submit_count = len(provider.submit_calls)
            asyncio.run(video.poll_media_job(session, job))
            session.commit()
            assert len(provider.submit_calls) == submit_count

    def test_unknown_provider_job_expires(self, session_factory):
        provider = FakeMediaProvider()
        with session_factory() as session:
            job = self._submitted_job(session, provider)
            job.provider_job_id = "disappeared"
            session.commit()
            asyncio.run(video.poll_media_job(session, job))
            session.commit()
            session.refresh(job)
            assert job.status == "failed"
            assert job.error_code == "provider_job_expired"

    def test_missing_provider_registration_is_resumable_not_failed(self, session_factory):
        provider = FakeMediaProvider()
        with session_factory() as session:
            job = self._submitted_job(session, provider)
            registry.clear_registry()
            asyncio.run(video.poll_media_job(session, job))
            session.commit()
            session.refresh(job)
            assert job.status == "resumable"
            assert job.error_code == "provider_missing"
            assert job.provider in (job.error_message or "")

    def test_missing_provider_retry_resumes_polling(self, session_factory):
        provider = FakeMediaProvider(poll_count_to_complete=2,
                                     result_bytes=mp4_bytes(),
                                     result_mime="video/mp4")
        with session_factory() as session:
            job = self._submitted_job(session, provider)
            registry.clear_registry()
            asyncio.run(video.poll_media_job(session, job))
            session.commit()
            session.refresh(job)
            assert job.status == "resumable"
        registry.register_provider(provider)
        with session_factory() as session:
            job = session.get(MediaJob, job.id)
            from app.media.service import retry_media_job

            asyncio.run(retry_media_job(session, job))
            session.commit()
            session.refresh(job)
            assert job.status == "submitted"
        for _ in range(4):
            with session_factory() as session:
                job = session.get(MediaJob, job.id)
                asyncio.run(video.poll_media_job(session, job))
                session.commit()
                session.refresh(job)
                if job.status == "completed":
                    break
        assert job.status == "completed"
        assert job.output_artifact_id is not None


class TestVideoValidation:
    def test_invalid_mp4_bytes_fail(self, session_factory):
        provider = FakeMediaProvider(poll_count_to_complete=1,
                                     result_bytes=b"garbage-not-video",
                                     result_mime="video/mp4")
        registry.register_provider(provider)
        with session_factory() as session:
            job, _ = asyncio.run(video.create_video_job(
                session, video_request(), conversation_id="c-1",
                idempotency_key="badv-1"))
            session.commit()
            asyncio.run(video.poll_media_job(session, job))
            session.commit()
            session.refresh(job)
            assert job.status == "failed"
            assert job.output_artifact_id is None

    def test_mime_mismatch_fails(self, session_factory):
        provider = FakeMediaProvider(poll_count_to_complete=1,
                                     result_bytes=mp4_bytes(),
                                     result_mime="video/webm")
        registry.register_provider(provider)
        with session_factory() as session:
            job, _ = asyncio.run(video.create_video_job(
                session, video_request(), conversation_id="c-1",
                idempotency_key="badv-2"))
            session.commit()
            asyncio.run(video.poll_media_job(session, job))
            session.commit()
            session.refresh(job)
            assert job.status == "failed"

    def test_oversized_video_fails(self, session_factory, monkeypatch):
        monkeypatch.setenv("MEDIA_MAX_OUTPUT_BYTES", "8")
        provider = FakeMediaProvider(poll_count_to_complete=1,
                                     result_bytes=mp4_bytes(200),
                                     result_mime="video/mp4")
        registry.register_provider(provider)
        with session_factory() as session:
            job, _ = asyncio.run(video.create_video_job(
                session, video_request(), conversation_id="c-1",
                idempotency_key="badv-3"))
            session.commit()
            asyncio.run(video.poll_media_job(session, job))
            session.commit()
            session.refresh(job)
            assert job.status == "failed"


class TestCancellation:
    def test_cancel_with_provider_support(self, session_factory):
        provider = FakeMediaProvider(poll_count_to_complete=50)
        registry.register_provider(provider)
        with session_factory() as session:
            job, _ = asyncio.run(video.create_video_job(
                session, video_request(), conversation_id="c-1",
                idempotency_key="cxl-1"))
            session.commit()
            result = video.cancel_media_job(session, job.id, conversation_id="c-1")
            session.commit()
            session.refresh(job)
            assert result is job
            assert job.status == "cancelled"
            assert job.cancelled_at is not None
            assert job.provider_job_id in provider.cancelled

    def test_cancel_without_provider_support(self, session_factory):
        provider = FakeMediaProvider(
            poll_count_to_complete=50,
            capabilities=ProviderCapabilities(
                name="fake", supports_video_generation=True,
                supported_formats=("mp4",), supports_cancellation=False))
        registry.register_provider(provider)
        with session_factory() as session:
            job, _ = asyncio.run(video.create_video_job(
                session, video_request(), conversation_id="c-1",
                idempotency_key="cxl-2"))
            session.commit()
            video.cancel_media_job(session, job.id, conversation_id="c-1")
            session.commit()
            session.refresh(job)
            assert job.status == "cancelled"
            assert provider.cancelled == []

    def test_cancel_other_conversation_rejected(self, session_factory):
        registry.register_provider(FakeMediaProvider(poll_count_to_complete=50))
        with session_factory() as session:
            job, _ = asyncio.run(video.create_video_job(
                session, video_request(), conversation_id="c-1",
                idempotency_key="cxl-3"))
            session.commit()
            assert video.cancel_media_job(session, job.id,
                                          conversation_id="c-other") is None

    def test_cancel_completed_job_is_noop(self, session_factory):
        provider = FakeMediaProvider(poll_count_to_complete=1,
                                     result_bytes=mp4_bytes(),
                                     result_mime="video/mp4")
        registry.register_provider(provider)
        with session_factory() as session:
            job, _ = asyncio.run(video.create_video_job(
                session, video_request(), conversation_id="c-1",
                idempotency_key="cxl-4"))
            session.commit()
            asyncio.run(video.poll_media_job(session, job))
            session.commit()
            session.refresh(job)
            assert job.status == "completed"
            video.cancel_media_job(session, job.id, conversation_id="c-1")
            session.commit()
            session.refresh(job)
            assert job.status == "completed"


class TestWorkerIntegration:
    def test_poll_active_media_jobs_batch(self, session_factory):
        provider = FakeMediaProvider(poll_count_to_complete=1,
                                     result_bytes=mp4_bytes(),
                                     result_mime="video/mp4")
        registry.register_provider(provider)
        with session_factory() as session:
            job, _ = asyncio.run(video.create_video_job(
                session, video_request(), conversation_id="c-1",
                idempotency_key="wrk-1"))
            session.commit()
        polled = video.poll_active_media_jobs(session_factory)
        assert polled == 1
        from app.models import MediaJob
        with session_factory() as session:
            refreshed = session.get(MediaJob, job.id)
            assert refreshed.status == "completed"

    def test_ffprobe_unavailable_uses_magic_bytes(self, session_factory):
        import shutil as _shutil
        if _shutil.which("ffprobe"):
            pytest.skip("ffprobe available on this machine")
        provider = FakeMediaProvider(poll_count_to_complete=1,
                                     result_bytes=mp4_bytes(),
                                     result_mime="video/mp4")
        registry.register_provider(provider)
        with session_factory() as session:
            job, _ = asyncio.run(video.create_video_job(
                session, video_request(), conversation_id="c-1",
                idempotency_key="probe-1"))
            session.commit()
            asyncio.run(video.poll_media_job(session, job))
            session.commit()
            session.refresh(job)
            assert job.status == "completed"
            assert video._probe_video(__file__) is None
