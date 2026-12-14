"""Phase 3: monitoring view — usage statistics endpoint and the live sandbox
jobs section of the health endpoint. Aggregates only: no content ever
leaves the database through these endpoints."""
from __future__ import annotations

import json
import time

import pytest

from app.models import AppState, Conversation, Message, SandboxFile, SandboxJob, Task


@pytest.fixture()
def client(session_factory, monkeypatch):
    from fastapi.testclient import TestClient

    from app.db import get_session
    from app.main import app

    monkeypatch.setenv("WORKER_TOKEN", "test-worker-token")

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


def _seed(session, current: float) -> None:
    conversation = Conversation(id="c-1", title="محادثة", created_at=current)
    session.add(conversation)
    session.add(Message(id="m-1", conversation_id="c-1", role="user",
                        text="نص", created_at=current))
    session.add(Task(id="t-1", prompt="مهمة", status="completed", executor="gemini",
                     created_at=current - 120.0, completed_at=current - 60.0,
                     max_attempts=3, drive_artifacts=[]))
    session.add(Task(id="t-2", prompt="مهمة فاشلة", status="failed",
                     executor="gemini", created_at=current - 300.0,
                     max_attempts=3, drive_artifacts=[]))
    session.add(Task(id="t-3", prompt="مهمة قديمة", status="completed",
                     executor="openrouter", created_at=current - 200_000.0,
                     completed_at=current - 190_000.0, max_attempts=3,
                     drive_artifacts=[]))
    session.add(SandboxJob(id="j-1", task_id="t-1", script="print(1)",
                           status="running", created_at=current - 30.0,
                           attempt_count=1, worker_id="bridge-1"))
    session.add(SandboxFile(id="f-1", task_id="t-1", filename="out.png",
                            data=b"bin", size=3, created_at=current))
    session.flush()


def test_usage_summary_aggregates(client, session_factory):
    current = time.time()
    with session_factory() as session:
        _seed(session, current)
        session.commit()

    body = client.get("/api/usage").json()
    assert body["tasks"]["total"] == 3
    assert body["tasks"]["by_status"]["completed"] == 2
    assert body["tasks"]["by_status"]["failed"] == 1
    assert body["tasks"]["last_24h_total"] == 2
    assert body["executors"]["gemini"]["total"] == 2
    assert body["executors"]["gemini"]["completed"] == 1
    assert body["executors"]["gemini"]["failed"] == 1
    assert body["executors"]["openrouter"]["total"] == 1
    assert body["duration"]["completed_count"] == 2
    assert body["duration"]["avg_seconds"] is not None
    assert body["sandbox"]["jobs_total"] == 1
    assert body["sandbox"]["files"] == 1
    assert body["conversations"] == {"total": 1, "messages": 1}


def test_usage_on_empty_database(client):
    body = client.get("/api/usage").json()
    assert body["tasks"]["total"] == 0
    assert body["executors"] == {}
    assert body["duration"]["avg_seconds"] is None
    assert body["sandbox"]["jobs_total"] == 0
    assert body["conversations"] == {"total": 0, "messages": 0}


def test_usage_contains_no_content(client, session_factory):
    current = time.time()
    with session_factory() as session:
        session.add(Task(id="t-sec", prompt="نص سري MY-TOKEN-VALUE",
                         status="completed", created_at=current - 10.0,
                         completed_at=current - 5.0, max_attempts=3,
                         drive_artifacts=[]))
        session.add(SandboxJob(id="j-sec", task_id="t-sec",
                               script="print('secret-script')",
                               status="completed", created_at=current - 9.0,
                               completed_at=current - 8.0))
        session.commit()

    raw = json.dumps(client.get("/api/usage").json())
    assert "MY-TOKEN-VALUE" not in raw
    assert "secret-script" not in raw


def test_health_reports_live_jobs(client, session_factory):
    current = time.time()
    with session_factory() as session:
        _seed(session, current)
        session.add(AppState(
            key="sandbox_bridge_heartbeat",
            value=json.dumps({"w": "bridge-1", "a": 1, "s": 1, "q": 0,
                              "ok": True, "l": 42, "mc": 2, "ts": current}),
        ))
        session.commit()

    body = client.get("/api/sandbox/health").json()
    assert body["status"] == "healthy"
    assert body["bridge"]["worker_id"] == "bridge-1"
    assert body["job_counts"]["running"] == 1
    jobs = body["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["task_id"] == "t-1"
    assert jobs[0]["status"] == "running"
    assert 25 <= jobs[0]["age_seconds"] <= 40
    assert "script" not in jobs[0]


def test_health_disconnected_without_heartbeat(client):
    body = client.get("/api/sandbox/health").json()
    assert body["status"] == "bridge_disconnected"
    assert body["bridge"] is None


def test_health_still_backward_compatible(client, session_factory):
    current = time.time()
    with session_factory() as session:
        session.add(AppState(
            key="sandbox_bridge_heartbeat",
            value=json.dumps({"w": "b", "a": 0, "s": 0, "q": 0,
                              "ok": False, "mc": 2, "ts": current}),
        ))
        session.commit()

    body = client.get("/api/sandbox/health").json()
    assert body["status"] == "sandbox_unavailable"
    assert "bridge" in body
