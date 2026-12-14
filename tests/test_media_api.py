"""API tests for media jobs and artifacts (Phase 8). All provider calls hit
the deterministic fake provider; no real external API is used."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import get_session
from app.main import app
from app.media import artifacts as artifact_store
from app.media import errors as me
from app.media import service
from app.media.models import MediaRequest
from app.media.providers import registry
from app.media.providers.fake import FakeMediaProvider


@pytest.fixture()
def client(session_factory, monkeypatch, tmp_path):
    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path / "media"))
    registry.clear_registry()
    yield registry  # tests register providers on this

    registry.clear_registry()


@pytest.fixture()
def api_client(client, session_factory):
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
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_session, None)


def png_bytes(w: int = 32, h: int = 16) -> bytes:
    return (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR"
            + w.to_bytes(4, "big") + h.to_bytes(4, "big")
            + b"\x08\x06\x00\x00\x00" + b"\x00" * 8)


def register_png_provider():
    provider = FakeMediaProvider(result_bytes=png_bytes(), result_mime="image/png")
    registry.register_provider(provider)
    return provider


def make_conversation(api_client) -> str:
    return api_client.post("/api/conversations", json={"title": "وسائط"}).json()["id"]


def run_image_job(session_factory, conversation_id: str, key: str):
    with session_factory() as session:
        job, _ = asyncio.run(service.create_image_job(
            session, MediaRequest(prompt="مدينة", output_format="png"),
            conversation_id=conversation_id, idempotency_key=key))
        session.commit()
        return job.id


class TestArtifactEndpoints:
    def test_get_artifact_metadata(self, api_client, session_factory):
        register_png_provider()
        conversation_id = make_conversation(api_client)
        job_id = run_image_job(session_factory, conversation_id, "api-1")
        result = api_client.get(f"/api/media-jobs/{job_id}/result",
                                params={"conversation_id": conversation_id}).json()
        assert result["status"] == "completed"
        artifact = result["artifact"]
        assert artifact["mime_type"] == "image/png"
        assert artifact["media_type"] == "image"
        assert "storage_path" not in artifact

        fetched = api_client.get(f"/api/artifacts/{artifact['id']}",
                                 params={"conversation_id": conversation_id})
        assert fetched.status_code == 200
        assert fetched.json()["sha256"] == artifact["sha256"]

    def test_download_artifact(self, api_client, session_factory):
        register_png_provider()
        conversation_id = make_conversation(api_client)
        job_id = run_image_job(session_factory, conversation_id, "api-dl")
        result = api_client.get(f"/api/media-jobs/{job_id}/result",
                                params={"conversation_id": conversation_id}).json()
        artifact_id = result["artifact"]["id"]
        response = api_client.get(f"/api/artifacts/{artifact_id}/download",
                                  params={"conversation_id": conversation_id})
        assert response.status_code == 200
        assert response.content == png_bytes()
        assert response.headers["content-type"].startswith("image/png")

    def test_missing_artifact_404(self, api_client):
        response = api_client.get("/api/artifacts/nope",
                                  params={"conversation_id": "c-1"})
        assert response.status_code == 404

    def test_unauthorized_artifact_from_other_conversation(self, api_client,
                                                           session_factory):
        register_png_provider()
        owner = make_conversation(api_client)
        other = make_conversation(api_client)
        job_id = run_image_job(session_factory, owner, "api-auth")
        result = api_client.get(f"/api/media-jobs/{job_id}/result",
                                params={"conversation_id": owner}).json()
        artifact_id = result["artifact"]["id"]
        assert api_client.get(f"/api/artifacts/{artifact_id}",
                              params={"conversation_id": other}).status_code == 404
        assert api_client.get(f"/api/artifacts/{artifact_id}/download",
                              params={"conversation_id": other}).status_code == 404
        assert api_client.get(f"/api/media-jobs/{job_id}",
                              params={"conversation_id": other}).status_code == 404


class TestJobEndpoints:
    def test_cancel_endpoint(self, api_client, session_factory):
        provider = FakeMediaProvider(poll_count_to_complete=50)
        client_fixture = client
        registry.register_provider(provider)
        conversation_id = make_conversation(api_client)
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, MediaRequest(prompt="مدينة"), conversation_id=conversation_id,
                idempotency_key="cx-api"))
            session.commit()
            job_id = job.id
        response = api_client.post(f"/api/media-jobs/{job_id}/cancel",
                                   params={"conversation_id": conversation_id})
        assert response.status_code == 200
        assert response.json()["status"] == "cancelled"
        assert provider.cancelled  # provider.cancel received a job id

    def test_retry_endpoint_on_failed_job(self, api_client, session_factory):
        conversation_id = make_conversation(api_client)
        failing = FakeMediaProvider(fail_submit=me.MediaPermanentError())
        registry.register_provider(failing)
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, MediaRequest(prompt="مدينة"), conversation_id=conversation_id,
                idempotency_key="rt-1"))
            session.commit()
            job_id = job.id
            assert job.status == "failed"

        healthy = register_png_provider()
        response = api_client.post(f"/api/media-jobs/{job_id}/retry",
                                   params={"conversation_id": conversation_id})
        assert response.status_code == 200
        assert response.json()["status"] == "completed"
        assert len(healthy.submit_calls) == 1

    def test_retry_active_job_conflict(self, api_client, session_factory):
        registry.register_provider(FakeMediaProvider(poll_count_to_complete=1,
                                                     result_bytes=png_bytes(),
                                                     result_mime="image/png"))
        conversation_id = make_conversation(api_client)
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, MediaRequest(prompt="مدينة"), conversation_id=conversation_id,
                idempotency_key="rt-2"))
            session.commit()
            job_id = job.id
        response = api_client.post(f"/api/media-jobs/{job_id}/retry",
                                   params={"conversation_id": conversation_id})
        assert response.status_code == 409


class TestCleanup:
    def test_cleanup_removes_abandoned_files_and_expires_stale_jobs(
            self, api_client, session_factory, tmp_path):
        provider = register_png_provider()
        conversation_id = make_conversation(api_client)
        job_id = run_image_job(session_factory, conversation_id, "clean-1")
        settings = get_settings()
        storage = tmp_path / "media"
        (storage / "abandoned.bin").write_bytes(b"junk")
        (storage / "subdir").mkdir()
        (storage / "subdir" / "nested.bin").write_bytes(b"keep? no")

        with session_factory() as session:
            from app.models import MediaJob
            stale = session.get(MediaJob, job_id)
            stale.created_at = 1.0
            stale.status = "processing"
            session.commit()
            stats = artifact_store.cleanup_media_storage(session, settings=settings)
            session.commit()
            assert stats["removed_files"] == 1
            assert stats["expired_jobs"] == 1
            session.refresh(stale)
            assert stale.status == "expired"
            assert (storage / "abandoned.bin").exists() is False

        # referenced artifact file survives cleanup
        result = api_client.get(f"/api/media-jobs/{job_id}/result",
                                params={"conversation_id": conversation_id})
        assert result.status_code == 200

    def test_duplicate_artifact_prevention(self, api_client, session_factory):
        register_png_provider()
        conversation_id = make_conversation(api_client)
        with session_factory() as session:
            job, _ = asyncio.run(service.create_image_job(
                session, MediaRequest(prompt="مدينة"), conversation_id=conversation_id,
                idempotency_key="dup-art"))
            session.commit()
            job_id = job.id
            from app.media import jobs as job_store
            from app.media.providers.base import ProviderDownload
            second = artifact_store.save_media_artifact(
                session, data=png_bytes(), mime_type="image/png",
                media_type="image", conversation_id=conversation_id,
                media_job_id=job_id)
            assert second.id == job.output_artifact_id
            assert session.query(type(job)).filter(
                type(job).id == job_id).count() == 1


class TestMediaCreationEndpoint:
    def _conversation(self, api_client):
        return api_client.post("/api/conversations", json={"title": "w"}).json()["id"]

    def test_image_generation_returns_artifact(self, api_client, session_factory):
        register_png_provider()
        conversation_id = self._conversation(api_client)
        response = api_client.post(f"/api/conversations/{conversation_id}/media",
                                   json={"media_type": "image", "operation": "generate",
                                         "prompt": "مدينة مستقبلية",
                                         "output_format": "png",
                                         "idempotency_key": "create-1"})
        assert response.status_code == 201
        body = response.json()
        assert body["status"] == "completed"
        assert body["artifact"]["mime_type"] == "image/png"

    def test_video_generation_is_async(self, api_client, session_factory):
        registry.register_provider(FakeMediaProvider(poll_count_to_complete=50))
        conversation_id = self._conversation(api_client)
        response = api_client.post(f"/api/conversations/{conversation_id}/media",
                                   json={"media_type": "video", "operation": "generate",
                                         "prompt": "روبوت", "output_format": "mp4",
                                         "duration_seconds": 5,
                                         "idempotency_key": "create-2"})
        assert response.status_code == 201
        body = response.json()
        assert body["status"] == "submitted"
        assert "artifact" not in body
        assert body["provider_job_id"]

    def test_duplicate_request_returns_same_job(self, api_client, session_factory):
        register_png_provider()
        conversation_id = self._conversation(api_client)
        payload = {"media_type": "image", "operation": "generate",
                   "prompt": "مدينة", "idempotency_key": "same-key"}
        first = api_client.post(f"/api/conversations/{conversation_id}/media",
                                json=payload).json()
        second = api_client.post(f"/api/conversations/{conversation_id}/media",
                                 json=payload).json()
        assert first["id"] == second["id"]

    def test_invalid_request_422(self, api_client, session_factory):
        register_png_provider()
        conversation_id = self._conversation(api_client)
        response = api_client.post(f"/api/conversations/{conversation_id}/media",
                                   json={"media_type": "pdf", "operation": "generate",
                                         "prompt": "x"})
        assert response.status_code == 422
        response = api_client.post(f"/api/conversations/{conversation_id}/media",
                                   json={"media_type": "image", "operation": "generate",
                                         "prompt": "x", "width": 10})
        assert response.status_code == 422

    def test_unavailable_provider_503(self, api_client, session_factory):
        registry.register_provider(FakeMediaProvider(available=False))
        conversation_id = self._conversation(api_client)
        response = api_client.post(f"/api/conversations/{conversation_id}/media",
                                   json={"media_type": "image", "operation": "generate",
                                         "prompt": "x"})
        assert response.status_code == 503

    def test_unknown_conversation_404(self, api_client):
        response = api_client.post("/api/conversations/ghost/media",
                                   json={"media_type": "image",
                                         "operation": "generate", "prompt": "x"})
        assert response.status_code == 404

    def test_missing_input_artifact_404(self, api_client, session_factory):
        register_png_provider()
        conversation_id = self._conversation(api_client)
        response = api_client.post(f"/api/conversations/{conversation_id}/media",
                                   json={"media_type": "image", "operation": "edit",
                                         "prompt": "عدّل", "input_artifact_id": "ghost"})
        assert response.status_code == 404
