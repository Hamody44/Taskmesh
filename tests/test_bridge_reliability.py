"""Reliability phases on the Taskmesh side: idempotent async start with
request_id, progress sequence dedup, adaptive polling, heartbeat + sandbox
health status, batch file upload, and cancel detection via progress 404."""
from __future__ import annotations

import base64

import pytest

import sandbox_bridge
from app import tasks as task_service
from app.models import AppState, SandboxJob, Task

from test_bridge_progress import bridge, _make  # noqa: F401


# ---------- bridge side ----------

def test_start_async_sends_stable_request_id(bridge):
    sandbox, worker = bridge
    sandbox_bridge.run_job(sandbox.job)
    assert sandbox.exec_requests
    assert sandbox.exec_requests[0]["request_id"] == "j1-1"


def test_start_async_retries_once_on_connection_failure(bridge, monkeypatch):
    sandbox, worker = bridge
    calls = {"n": 0}
    real = sandbox_bridge._sandbox

    def flaky(path, payload=None, method="POST", raw=None, timeout=60):
        if path.endswith("/exec") and calls["n"] == 0:
            calls["n"] += 1
            raise OSError("connection reset")
        return real(path, payload, method, raw, timeout)

    monkeypatch.setattr(sandbox_bridge, "_sandbox", flaky)
    exec_id = sandbox_bridge._start_async("aabbccddeeff0011", 10, "j1-1")
    assert exec_id == "exec-1"


def test_progress_404_cancels_the_execution(bridge, monkeypatch):
    sandbox, worker = bridge
    sandbox.poll_states = [{"done": False, "stdout": "partial\n", "stderr": ""}]

    def progress_404(path, payload):
        raise sandbox_bridge.urllib.error.HTTPError(
            path, 404, "gone", {}, None)

    monkeypatch.setattr(sandbox_bridge, "_worker", progress_404)
    code, output = sandbox_bridge.run_job(sandbox.job)
    assert code == 1
    assert "أُلغيت" in output


def test_adaptive_poll_intervals():
    assert sandbox_bridge._next_poll_interval(0, 0) <= 1.0
    assert sandbox_bridge._next_poll_interval(20, 0) == sandbox_bridge.PROGRESS_POLL
    assert sandbox_bridge._next_poll_interval(20, 3) >= 4.0


def test_timeout_cancels_the_remote_execution(bridge, monkeypatch):
    sandbox, worker = bridge
    sandbox.poll_states = [{"done": False, "stdout": "x\n", "stderr": ""}]
    monkeypatch.setattr(sandbox_bridge, "POLL_GRACE_SECONDS", 10_000)
    monkeypatch.setattr(sandbox_bridge, "RUN_TIMEOUT", 0)
    monkeypatch.setattr(sandbox_bridge, "DEADLINE_SLACK", 0)
    cancelled = []
    monkeypatch.setattr(sandbox_bridge, "_cancel_exec",
                        lambda sid, exec_id: cancelled.append((sid, exec_id)) or True)
    code, output = sandbox_bridge.run_job(sandbox.job)
    assert code == 124 and cancelled


# ---------- workshop side ----------

@pytest.fixture()
def client(session_factory, monkeypatch):
    from fastapi.testclient import TestClient

    from app.db import get_session
    from app.main import app
    from app.routing import RoutingDecision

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
    monkeypatch.setattr(
        "app.tasks.recommend_executor",
        lambda task_id, prompt: RoutingDecision("gemini", "gemini-3.5-flash-lite", "test"),
    )
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_session, None)


def _job_with_task(session_factory, task_id="rl-1"):
    with session_factory() as session:
        session.add(Task(id=task_id, prompt="مهمة", status="sandbox_wait",
                         recommended_executor="gemini", created_at=1.0, max_attempts=3,
                         drive_artifacts=[], sandbox=True))
        job = task_service.create_sandbox_job(session, task_id, "print('x')")
        session.commit()
        return job.id


def _progress(client, job_id, seq, output="data"):
    return client.post("/api/worker/sandbox/progress",
                       headers={"X-Worker-Token": "test-worker-token"},
                       json={"job_id": job_id, "output": output, "seq": seq,
                             "key": f"{job_id}-{seq}"})


def test_duplicate_progress_seq_is_ignored_without_write(client, session_factory):
    job_id = _job_with_task(session_factory)
    assert _progress(client, job_id, 1, "first").status_code == 200
    with session_factory() as session:
        job = session.get(SandboxJob, job_id)
        first_updated, first_output = job.updated_at, job.partial_output
    assert _progress(client, job_id, 1, "duplicate").status_code == 200
    assert _progress(client, job_id, 0, "older").status_code == 200
    with session_factory() as session:
        job = session.get(SandboxJob, job_id)
        assert job.partial_output == first_output
        assert job.progress_seq == 1
    assert _progress(client, job_id, 2, "second").status_code == 200
    with session_factory() as session:
        job = session.get(SandboxJob, job_id)
        assert job.partial_output == "second"
        assert job.progress_seq == 2


def test_claim_clears_progress_seq(client, session_factory):
    job_id = _job_with_task(session_factory)
    _progress(client, job_id, 5, "tail")
    with session_factory() as session:
        task_service.claim_sandbox_job(session, "w1")
        session.commit()
    with session_factory() as session:
        job = session.get(SandboxJob, job_id)
        assert job.progress_seq is None and job.partial_output is None


def test_heartbeat_stores_single_row_and_reports_status(client, session_factory):
    job_id = _job_with_task(session_factory)
    body = {"worker_id": "bridge-1", "active_jobs": 1, "sandbox_active": 1,
            "sandbox_queued": 0, "sandbox_mode": "direct", "sandbox_ok": True,
            "last_latency_ms": 42, "sandbox_max_concurrent": 1}
    assert client.post("/api/worker/sandbox/heartbeat", json=body).status_code == 401
    response = client.post("/api/worker/sandbox/heartbeat",
                           headers={"X-Worker-Token": "test-worker-token"}, json=body)
    assert response.status_code == 200
    client.post("/api/worker/sandbox/heartbeat",
                headers={"X-Worker-Token": "test-worker-token"}, json=body)
    with session_factory() as session:
        rows = session.query(AppState).filter(
            AppState.key == "sandbox_bridge_heartbeat").all()
        assert len(rows) == 1
    status = client.get("/api/sandbox/health").json()
    assert status["status"] == "healthy"
    assert status["bridge"]["worker_id"] == "bridge-1"


def test_sandbox_health_reports_unavailable_and_overloaded(client, session_factory):
    headers = {"X-Worker-Token": "test-worker-token"}
    client.post("/api/worker/sandbox/heartbeat", headers=headers,
                json={"worker_id": "b", "sandbox_ok": False})
    assert client.get("/api/sandbox/health").json()["status"] == "sandbox_unavailable"
    client.post("/api/worker/sandbox/heartbeat", headers=headers,
                json={"worker_id": "b", "sandbox_ok": True, "sandbox_active": 1,
                      "sandbox_queued": 2, "sandbox_max_concurrent": 1})
    assert client.get("/api/sandbox/health").json()["status"] == "sandbox_overloaded"
    with session_factory() as session:
        state = session.get(AppState, "sandbox_bridge_heartbeat")
        import json as _json
        record = _json.loads(state.value)
        record["ts"] = 1.0
        state.value = _json.dumps(record, separators=(",", ":"))
        session.commit()
    status = client.get("/api/sandbox/health").json()
    assert status["status"] == "bridge_disconnected" and status["stale"] is True


def test_batch_file_upload(client, session_factory, monkeypatch):
    monkeypatch.setenv("SANDBOX_MAX_FILE_BYTES", "100")
    job_id = _job_with_task(session_factory)
    files = [("files", ("chart.png", b"\x89PNG", "image/png")),
             ("files", ("notes.txt", b"hallo", "text/plain")),
             ("files", ("bad.exe", b"MZ", "application/octet-stream")),
             ("files", ("huge.txt", b"0" * 200, "text/plain"))]
    response = client.post("/api/worker/sandbox/files/batch",
                           headers={"X-Worker-Token": "test-worker-token"},
                           data={"job_id": job_id}, files=files)
    assert response.status_code == 200
    body = response.json()
    assert sorted(f["filename"] for f in body["stored"]) == ["chart.png", "notes.txt"]
    assert any(s["filename"] == "bad.exe" for s in body["skipped"])
    with session_factory() as session:
        files_out = task_service.serialize_task(
            session, session.get(Task, "rl-1"))["sandbox_files"]
    assert sorted(f["filename"] for f in files_out) == ["chart.png", "notes.txt"]


def test_batch_upload_requires_token(client, session_factory):
    job_id = _job_with_task(session_factory)
    response = client.post("/api/worker/sandbox/files/batch",
                           data={"job_id": job_id},
                           files=[("files", ("a.txt", b"x", "text/plain"))])
    assert response.status_code == 401


def test_bridge_sends_final_progress_before_result(bridge):
    sandbox, worker = bridge
    sandbox.poll_states = [{"done": False, "stdout": "step\n", "stderr": ""}]
    sandbox.poll_states_final = {"done": True, "exit_code": 0, "timed_out": False,
                                 "stdout": "step\n42", "stderr": ""}
    code, output = sandbox_bridge.run_job(sandbox.job)
    assert code == 0
    seqs = [p.get("seq") for p in worker.progress]
    assert seqs == sorted(seqs) and len(seqs) >= 2
    assert "42" in worker.progress[-1]["output"]
