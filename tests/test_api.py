"""API tests with mocked coordinator; no real provider or Drive calls."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import tasks as task_service
from app.config import ConfigError, get_settings
from app.main import app
from app.db import get_session
from app.routing import RoutingDecision


@pytest.fixture()
def client(session_factory, monkeypatch):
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
    monkeypatch.setattr(
        "app.tasks.recommend_executor",
        lambda task_id, prompt: RoutingDecision("gemini", "gemini-3.5-flash-lite", "test"),
    )
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_session, None)


def test_health(client):
    body = client.get("/api/health").json()
    assert body == {"status": "ok", "app": "workshop"}


def test_create_task_persists_recommendation(client, session_factory):
    response = client.post("/api/tasks", json={"prompt": "لخّص هذا النص"})
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "queued"
    assert body["recommended_executor"] == "gemini"
    assert body["recommended_model"] == "gemini-3.5-flash-lite"

    with session_factory() as session:
        task = task_service.get_task(session, body["id"])
        assert task is not None
        assert task.prompt == "لخّص هذا النص"
        assert task.recommended_model == "gemini-3.5-flash-lite"


def test_list_and_get_task(client):
    created = client.post("/api/tasks", json={"prompt": "مهمة أولى"}).json()
    listed = client.get("/api/tasks").json()
    assert [t["id"] for t in listed] == [created["id"]]

    detail = client.get(f"/api/tasks/{created['id']}").json()
    assert detail["prompt"] == "مهمة أولى"
    assert client.get("/api/tasks/does-not-exist").status_code == 404


def test_prompt_validation(client):
    assert client.post("/api/tasks", json={"prompt": ""}).status_code == 422
    assert client.post("/api/tasks", json={"prompt": "x" * 9000}).status_code == 422


def test_create_task_does_not_execute(client, session_factory, monkeypatch):
    def forbidden(prompt):
        raise AssertionError("executors must never run in the API process")

    monkeypatch.setitem(__import__("app.worker", fromlist=["EXECUTE"]).EXECUTE, "gemini", forbidden)
    monkeypatch.setitem(__import__("app.worker", fromlist=["EXECUTE"]).EXECUTE, "cloudflare", forbidden)
    response = client.post("/api/tasks", json={"prompt": "مهمة"})
    assert response.status_code == 201


def test_drive_status_endpoint(client):
    body = client.get("/oauth/drive/status").json()
    assert set(body.keys()) == {"configured", "authorized"}
    assert body["authorized"] is False


def test_oauth_start_requires_configuration(client, monkeypatch):
    monkeypatch.setattr("app.main.drive.drive_oauth_configured", lambda: False)
    assert client.get("/oauth/drive/start").status_code == 503


def test_artifact_upload_404_for_unknown_task(client):
    response = client.post(
        "/api/tasks/unknown/artifacts",
        files={"file": ("out.txt", b"data", "text/plain")},
    )
    assert response.status_code == 404


def test_cancel_queued_task(client, session_factory):
    created = client.post("/api/tasks", json={"prompt": "مهمة للإلغاء"}).json()
    response = client.post(f"/api/tasks/{created['id']}/cancel")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "failed"
    assert "أُلغيت" in (body["error"] or "")

    detail = client.get(f"/api/tasks/{created['id']}").json()
    assert detail["status"] == "failed"


def test_cancel_completed_task_conflicts(client, session_factory):
    created = client.post("/api/tasks", json={"prompt": "مهمة"}).json()
    with session_factory() as session:
        task = task_service.get_task(session, created["id"])
        task.status = "completed"
        session.commit()
    assert client.post(f"/api/tasks/{created['id']}/cancel").status_code == 409


def test_cancel_unknown_task_404(client):
    assert client.post("/api/tasks/nope/cancel").status_code == 404


def test_production_rejects_sqlite(monkeypatch):
    monkeypatch.setenv("WORKSHOP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///workshop.db")
    with pytest.raises(ConfigError, match="PostgreSQL"):
        get_settings().validate_database()


def test_production_accepts_postgres(monkeypatch):
    monkeypatch.setenv("WORKSHOP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@db:5432/workshop")
    get_settings().validate_database()


def test_providers_endpoint_reports_states_without_secrets(client, session_factory):
    from app.models import ExecutorLease
    from app.tasks import now as task_now

    body = client.get("/api/providers").json()
    assert isinstance(body["coordinator_configured"], bool)
    assert [w["id"] for w in body["workers"]] == ["gemini", "cloudflare", "openrouter", "custom"]
    for worker in body["workers"]:
        assert worker["state"] in ("ready", "busy", "cooldown", "unconfigured", "disabled")
        assert set(worker) == {"id", "state", "model_set"}

    with session_factory() as session:
        session.add(ExecutorLease(executor="gemini", task_id="lease-task",
                                  lease_until=task_now() + 999))
        session.commit()
    body = client.get("/api/providers").json()
    gemini = next(w for w in body["workers"] if w["id"] == "gemini")
    assert gemini["state"] == "busy"
