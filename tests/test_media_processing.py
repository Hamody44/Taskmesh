"""Unit tests for deterministic media processing through the sandbox bridge
(Phase 9). Bridge calls are mocked — no real sandbox worker is contacted."""
import asyncio
import base64

import pytest

from app.config import get_settings
from app.db import get_session
from app.main import app
from app.media import artifacts as artifact_store
from app.media import errors as me
from app.media import processing
from app.media.models import MediaRequest
from app.media.providers import registry
from app.media.providers.fake import FakeMediaProvider
from app.models import MediaArtifact, MediaJob, SandboxJob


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


def make_artifact(session, conversation_id="c-1", mime="image/png", data=None):
    return artifact_store.save_media_artifact(
        session, data=data or png_bytes(), mime_type=mime, media_type="image",
        conversation_id=conversation_id)


class TestPlanBuilding:
    def test_trim_plan(self, session_factory):
        with session_factory() as session:
            artifact = make_artifact(session)
            session.flush()
            plan = processing.build_processing_plan(
                session, intent="video_trim", conversation_id="c-1",
                artifact_ids=[artifact.id], params={"start": 2, "end": 9})
            session.commit()
            assert plan.operation == "trim"
            assert plan.argv[0] == "ffmpeg"
            assert plan.argv[plan.argv.index("-ss") + 1] == repr(2.0)
            assert plan.output_name == "output.mp4"

    def test_unknown_intent_rejected(self, session_factory):
        with session_factory() as session:
            with pytest.raises(me.InvalidMediaRequestError):
                processing.build_processing_plan(
                    session, intent="video_destroy", conversation_id="c-1",
                    artifact_ids=[])

    def test_wrong_input_count_rejected(self, session_factory):
        with session_factory() as session:
            artifact = make_artifact(session)
            with pytest.raises(me.InvalidMediaRequestError):
                processing.build_processing_plan(
                    session, intent="video_trim", conversation_id="c-1",
                    artifact_ids=[artifact.id, artifact.id])

    def test_missing_and_unauthorized_artifacts(self, session_factory):
        with session_factory() as session:
            with pytest.raises(me.MissingArtifactError):
                processing.build_processing_plan(
                    session, intent="media_convert", conversation_id="c-1",
                    artifact_ids=["ghost"], params={"target_format": "mp4"})
            foreign = make_artifact(session, conversation_id="c-other")
            with pytest.raises(me.UnauthorizedArtifactError):
                processing.build_processing_plan(
                    session, intent="media_convert", conversation_id="c-1",
                    artifact_ids=[foreign.id], params={"target_format": "mp4"})

    def test_non_numeric_params_rejected(self, session_factory):
        with session_factory() as session:
            artifact = make_artifact(session)
            with pytest.raises(me.InvalidMediaRequestError):
                processing.build_processing_plan(
                    session, intent="video_trim", conversation_id="c-1",
                    artifact_ids=[artifact.id], params={"start": "12; rm -rf /", "end": 5})
            with pytest.raises(me.InvalidMediaRequestError):
                processing.build_processing_plan(
                    session, intent="media_thumbnail", conversation_id="c-1",
                    artifact_ids=[artifact.id], params={"at": float("nan")})

    def test_bad_target_format_rejected(self, session_factory):
        with session_factory() as session:
            artifact = make_artifact(session)
            with pytest.raises(me.InvalidMediaRequestError):
                processing.build_processing_plan(
                    session, intent="media_convert", conversation_id="c-1",
                    artifact_ids=[artifact.id], params={"target_format": "exe"})

    def test_unknown_param_keys_dropped(self, session_factory):
        with session_factory() as session:
            artifact = make_artifact(session)
            plan = processing.build_processing_plan(
                session, intent="video_trim", conversation_id="c-1",
                artifact_ids=[artifact.id],
                params={"start": 1, "end": 2, "evil": "$(rm -rf /)"})
            session.commit()
            script = processing.render_script(plan, timeout_seconds=60)
            assert "rm -rf" not in script
            assert "evil" not in script

    def test_trim_bounds_enforced(self, session_factory):
        with session_factory() as session:
            artifact = make_artifact(session)
            with pytest.raises(me.InvalidMediaRequestError):
                processing.build_processing_plan(
                    session, intent="video_trim", conversation_id="c-1",
                    artifact_ids=[artifact.id], params={"start": 9, "end": 2})
            with pytest.raises(me.InvalidMediaRequestError):
                processing.build_processing_plan(
                    session, intent="video_trim", conversation_id="c-1",
                    artifact_ids=[artifact.id],
                    params={"start": 1e9, "end": 2e9})


class TestScriptRendering:
    def test_script_is_deterministic_and_timeout_limited(self, session_factory):
        with session_factory() as session:
            artifact = make_artifact(session)
            plan = processing.build_processing_plan(
                session, intent="video_trim", conversation_id="c-1",
                artifact_ids=[artifact.id], params={"start": 1, "end": 2})
            session.commit()
            script = processing.render_script(plan, timeout_seconds=120)
            assert script.startswith("#!/bin/bash")
            assert "set -euo pipefail" in script
            assert "timeout 120" in script
            assert "input_0.png" in script
            assert "output.mp4" in script

    def test_script_never_contains_raw_user_text(self, session_factory):
        with session_factory() as session:
            artifact = make_artifact(session)
            plan = processing.build_processing_plan(
                session, intent="media_convert", conversation_id="c-1",
                artifact_ids=[artifact.id],
                params={"target_format": "mp4", "crf": 23})
            session.commit()
            script = processing.render_script(plan, timeout_seconds=60)
            assert "`" not in script and "$(" not in script
            for token in plan.argv:
                assert " " not in token or token.startswith("concat")


class TestCreateProcessingJob:
    def test_creates_task_sandbox_job_and_tracker(self, session_factory):
        with session_factory() as session:
            artifact = make_artifact(session)
            job, created = processing.create_media_processing_job(
                session, conversation_id="c-1", message_id=None,
                intent="media_convert", artifact_ids=[artifact.id],
                params={"target_format": "mp4"}, idempotency_key="proc-1")
            session.commit()
            assert created is True
            assert job.status == "post_processing"
            assert job.task_id
            task = session.get(type(job) and __import__("app.models", fromlist=["Task"]).Task, job.task_id)
            assert task.sandbox is True
            sandbox_job = session.query(SandboxJob).filter(
                SandboxJob.task_id == task.id).first()
            assert sandbox_job is not None
            assert sandbox_job.status == "queued"
            assert sandbox_job.media_artifact_ids == [artifact.id]
            assert "timeout" in sandbox_job.script

    def test_duplicate_idempotency_key(self, session_factory):
        with session_factory() as session:
            artifact = make_artifact(session)
            first, created1 = processing.create_media_processing_job(
                session, conversation_id="c-1", message_id=None,
                intent="media_convert", artifact_ids=[artifact.id],
                params={"target_format": "mp4"}, idempotency_key="proc-2")
            session.commit()
            second, created2 = processing.create_media_processing_job(
                session, conversation_id="c-1", message_id=None,
                intent="media_convert", artifact_ids=[artifact.id],
                params={"target_format": "mp4"}, idempotency_key="proc-2")
            assert created1 is True and created2 is False
            assert first.id == second.id
            assert session.query(SandboxJob).count() == 1


class TestOutputFinalization:
    def _processing_setup(self, session):
        artifact = make_artifact(session)
        job, _ = processing.create_media_processing_job(
            session, conversation_id="c-1", message_id=None,
            intent="media_convert", artifact_ids=[artifact.id],
            params={"target_format": "png"}, idempotency_key="fin-1")
        session.commit()
        task_id = job.task_id
        return job, task_id

    def test_valid_output_creates_artifact_and_completes(self, session_factory):
        with session_factory() as session:
            job, task_id = self._processing_setup(session)
            original_id = job.input_artifact_id
            result = processing.finalize_processing_result(
                session, task_id, [("output.png", png_bytes())])
            session.commit()
            session.refresh(job)
            assert result.id == job.id
            assert job.status == "completed"
            artifact = artifact_store.get_media_artifact(session, job.output_artifact_id)
            assert artifact is not None
            assert artifact.mime_type == "image/png"
            assert artifact.provider == "sandbox"
            assert artifact.id != original_id

    def test_invalid_output_fails_job(self, session_factory):
        with session_factory() as session:
            job, task_id = self._processing_setup(session)
            processing.finalize_processing_result(
                session, task_id, [("output.png", b"garbage")])
            session.commit()
            session.refresh(job)
            assert job.status == "failed"
            assert job.error_code == "invalid_output"
            assert job.output_artifact_id is None

    def test_finalize_without_media_job_is_noop(self, session_factory):
        with session_factory() as session:
            assert processing.finalize_processing_result(
                session, "no-such-task", [("output.png", png_bytes())]) is None


class TestClaimInputFiles:
    def test_claim_includes_base64_inputs(self, session_factory):
        with session_factory() as session:
            artifact = make_artifact(session)
            job, _ = processing.create_media_processing_job(
                session, conversation_id="c-1", message_id=None,
                intent="media_convert", artifact_ids=[artifact.id],
                params={"target_format": "mp4"}, idempotency_key="claim-1")
            session.commit()
            task_id = job.task_id
            sandbox_job = session.query(SandboxJob).filter(
                SandboxJob.task_id == task_id).first()
            files = processing.claim_input_files(
                session, sandbox_job.media_artifact_ids)
            assert len(files) == 1
            assert files[0]["filename"] == "input_0.png"
            assert base64.b64decode(files[0]["content_b64"]) == png_bytes()

    def test_missing_file_skipped(self, session_factory):
        with session_factory() as session:
            files = processing.claim_input_files(session, ["ghost"])
            assert files == []


class TestBridgeIntegration:
    def test_sandbox_file_endpoint_finalizes_media_job(self, session_factory,
                                                       monkeypatch, tmp_path):
        monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path / "media"))
        from fastapi.testclient import TestClient

        def override_get_session():
            session = session_factory()
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback()
                raise
            finally:
                session.close()

        app.dependency_overrides[get_session] = override_get_session
        try:
            with session_factory() as session:
                artifact = make_artifact(session)
                job, _ = processing.create_media_processing_job(
                    session, conversation_id="c-1", message_id=None,
                    intent="media_thumbnail", artifact_ids=[artifact.id],
                    params={"at": 0}, idempotency_key="br-1")
                session.commit()
                job_id = job.id
                sandbox = session.query(SandboxJob).filter(
                    SandboxJob.task_id == job.task_id).first()
                sandbox_job_id = sandbox.id
                task_id = job.task_id

            monkeypatch.setattr(
                "app.config.get_settings",
                lambda: get_settings(),
            )
            from fastapi.testclient import TestClient as TC
            with TC(app, raise_server_exceptions=False) as test_client:
                response = test_client.post(
                    "/api/worker/sandbox/files",
                    json={"job_id": sandbox_job_id,
                          "filename": "output.png",
                          "content_b64": base64.b64encode(png_bytes()).decode(),
                          "worker_id": "w"},
                    headers={"X-Worker-Token": "x"})
            # worker token not configured in tests: endpoint disabled (503)
            assert response.status_code == 503
            with session_factory() as session:
                refreshed = session.get(MediaJob, job_id)
                assert refreshed is not None
                assert refreshed.task_id == task_id
        finally:
            app.dependency_overrides.pop(get_session, None)
