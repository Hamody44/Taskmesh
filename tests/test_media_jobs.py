"""Unit tests for MediaJob persistence (Phase 5)."""
import pytest
import sqlalchemy.exc

from app.db import get_engine, init_db
from app.media.jobs import (
    create_media_job,
    find_by_idempotency_key,
    get_media_job,
    mark_cancelled,
    mark_completed,
    mark_failed,
    mark_resumable,
    mark_status,
    mark_submitted,
    serialize_media_job,
)
from app.media.models import MediaRequest
from app.models import Base, MediaJob


@pytest.fixture()
def session_factory():
    engine = get_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=engine)
    try:
        yield factory
    finally:
        engine.dispose()


def image_request(**kw):
    return MediaRequest(prompt="مدينة مستقبلية", **kw)


class TestCreation:
    def test_create_with_defaults(self, session_factory):
        with session_factory() as session:
            job, created = create_media_job(
                session, image_request(),
                conversation_id="c-1", message_id="m-1",
                idempotency_key="idem-1",
            )
            session.commit()
            assert created is True
            assert job.status == "created"
            assert job.media_type == "image"
            assert job.provider is None
            assert job.progress is None
            assert job.idempotency_key == "idem-1"

    def test_duplicate_idempotency_key_returns_existing(self, session_factory):
        with session_factory() as session:
            first, created1 = create_media_job(
                session, image_request(), idempotency_key="idem-1")
            session.commit()
            second, created2 = create_media_job(
                session, image_request(), idempotency_key="idem-1")
            assert created1 is True
            assert created2 is False
            assert first.id == second.id
            assert session.query(MediaJob).count() == 1

    def test_different_keys_create_separate_jobs(self, session_factory):
        with session_factory() as session:
            create_media_job(session, image_request(), idempotency_key="a")
            create_media_job(session, image_request(), idempotency_key="b")
            session.commit()
            assert session.query(MediaJob).count() == 2

    def test_unique_constraint_enforced(self, session_factory):
        with session_factory() as session:
            session.add(MediaJob(
                id="j-1", media_type="image", operation="generate",
                prompt="x", status="created", idempotency_key="dup",
                created_at=1.0,
            ))
            session.add(MediaJob(
                id="j-2", media_type="image", operation="generate",
                prompt="x", status="created", idempotency_key="dup",
                created_at=2.0,
            ))
            with pytest.raises(sqlalchemy.exc.IntegrityError):
                session.commit()

    def test_null_idempotency_keys_allowed(self, session_factory):
        with session_factory() as session:
            create_media_job(session, image_request())
            create_media_job(session, image_request())
            session.commit()
            assert session.query(MediaJob).count() == 2


class TestTransitions:
    def make_job(self, session):
        job, _ = create_media_job(session, image_request(), idempotency_key="k")
        session.flush()
        return job

    def test_full_lifecycle(self, session_factory):
        with session_factory() as session:
            job = self.make_job(session)
            mark_submitted(job, provider="fake", provider_job_id="pj-1")
            assert job.status == "submitted"
            assert job.provider == "fake"
            assert job.provider_job_id == "pj-1"
            assert job.attempt_number == 1
            assert job.submitted_at is not None

            mark_status(job, "processing", progress=40.0)
            assert job.status == "processing"
            assert job.progress == 40.0
            assert job.last_polled_at is not None

            mark_status(job, "downloading")
            mark_completed(job, output_artifact_id="art-1")
            assert job.status == "completed"
            assert job.output_artifact_id == "art-1"
            assert job.progress == 100.0
            assert job.completed_at is not None
            session.commit()

    def test_failed_job_stores_code_and_message(self, session_factory):
        with session_factory() as session:
            job = self.make_job(session)
            mark_submitted(job, provider="fake", provider_job_id="pj-2")
            mark_failed(job, error_code="provider_error",
                        error_message="تعذر توليد الصورة")
            assert job.status == "failed"
            assert job.error_code == "provider_error"
            assert job.completed_at is not None
            session.commit()

    def test_failed_message_with_secret_sanitized(self, session_factory):
        with session_factory() as session:
            job = self.make_job(session)
            mark_failed(job, error_code="x",
                        error_message="bad api_key=sk-abcdefabcdefabcdef")
            assert "sk-" not in (job.error_message or "")

    def test_cancelled_job(self, session_factory):
        with session_factory() as session:
            job = self.make_job(session)
            mark_submitted(job, provider="fake", provider_job_id="pj-3")
            mark_cancelled(job)
            assert job.status == "cancelled"
            assert job.cancelled_at is not None
            session.commit()

    def test_resumable_after_interruption(self, session_factory):
        with session_factory() as session:
            job = self.make_job(session)
            mark_submitted(job, provider="fake", provider_job_id="pj-4")
            mark_resumable(job)
            assert job.status == "resumable"
            session.commit()

    def test_unknown_status_rejected(self, session_factory):
        with session_factory() as session:
            job = self.make_job(session)
            with pytest.raises(Exception):
                mark_status(job, "flying")

    def test_terminal_states_are_sticky(self, session_factory):
        with session_factory() as session:
            job = self.make_job(session)
            mark_completed(job, output_artifact_id="art-2")
            with pytest.raises(Exception):
                mark_failed(job, error_code="late")
            with pytest.raises(Exception):
                mark_cancelled(job)
            session.commit()

    def test_progress_bounds(self, session_factory):
        with session_factory() as session:
            job = self.make_job(session)
            mark_status(job, "processing", progress=150.0)
            assert job.progress is None


class TestRollback:
    def test_rollback_discards_uncommitted_job(self, session_factory):
        with session_factory() as session:
            create_media_job(session, image_request(), idempotency_key="rb-1")
            session.rollback()
            assert session.query(MediaJob).count() == 0

    def test_same_key_reusable_after_rollback(self, session_factory):
        with session_factory() as session:
            create_media_job(session, image_request(), idempotency_key="rb-2")
            session.rollback()
            job, created = create_media_job(
                session, image_request(), idempotency_key="rb-2")
            session.commit()
            assert created is True
            assert get_media_job(session, job.id) is job


class TestSerialization:
    def test_serialize_safe_fields(self, session_factory):
        with session_factory() as session:
            job, _ = create_media_job(
                session, image_request(width=1024, height=576),
                conversation_id="c-1", idempotency_key="ser-1")
            mark_submitted(job, provider="fake", provider_job_id="pj-9")
            session.commit()
            data = serialize_media_job(job)
            assert data["provider_job_id"] == "pj-9"
            assert data["status"] == "submitted"
            assert "prompt" not in data
            assert "error_message" in data or data["error_message"] is None
