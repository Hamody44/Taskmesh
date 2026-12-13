"""Live progress streaming: the bridge starts ai-sandbox's async execution,
polls partial output, reports it to the workshop, and keeps the synchronous
path as fallback. Both ai-sandbox and the workshop worker are faked locally."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import sandbox_bridge
from app import tasks as task_service
from app.models import SandboxJob, Task


class FakeSandbox(BaseHTTPRequestHandler):
    """ai-sandbox stand-in: async exec with a scripted poll sequence."""

    def _json(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}") if length else {}
        if self.path == "/sessions":
            return self._json(201, {"id": "aabbccddeeff0011"})
        if self.path.endswith("/exec"):
            if payload.get("async"):
                if self.server.reject_async:
                    return self._json(400, {"error": "no async"})
                self.server.exec_requests.append(payload)
                return self._json(202, {"exec_id": "exec-1"})
            self.server.sync_requests += 1
            return self._json(200, self.server.sync_result)
        return self._json(404, {"error": "not found"})

    def do_GET(self):
        if "/exec/exec-1" in self.path:
            if self.server.poll_404:
                self.send_response(404)
                self.end_headers()
                return
            state = self.server.poll_states.pop(0) if self.server.poll_states else self.server.poll_states_final
            return self._json(200, state)
        return self._json(404, {"error": "not found"})

    def do_PUT(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        return self._json(200, {"ok": True})

    def do_DELETE(self):
        return self._json(200, {"deleted": True})

    def log_message(self, *args):
        pass


class FakeWorker(BaseHTTPRequestHandler):
    def _json(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/api/worker/sandbox/claim":
            if self.server.claimed:
                return self._json(200, {"job": None})
            self.server.claimed = True
            return self._json(200, {"job": self.server.job})
        if self.path == "/api/worker/sandbox/progress":
            self.server.progress.append(payload)
            return self._json(200, {"ok": True})
        self.server.results.append(payload)
        return self._json(200, {"status": "completed"})

    def log_message(self, *args):
        pass


def _make(job=None, poll_states=None, poll_final=None, sync_result=None,
          reject_async=False, poll_404=False):
    sandbox = HTTPServer(("127.0.0.1", 0), FakeSandbox)
    worker = HTTPServer(("127.0.0.1", 0), FakeWorker)
    for server in (sandbox, worker):
        server.job = job or {"id": "j1", "task_id": "t1", "github_repo": None,
                             "github_branch": None, "script": "print(42)"}
        server.claimed = False
        server.progress = []
        server.results = []
        server.exec_requests = []
        server.sync_requests = 0
        server.sync_result = sync_result or {"exit_code": 0, "timed_out": False,
                                             "stdout": "42", "stderr": ""}
        server.poll_states = poll_states or []
        server.poll_states_final = poll_final or {"done": True, "exit_code": 0,
                                                  "timed_out": False, "stdout": "42",
                                                  "stderr": ""}
        server.reject_async = reject_async
        server.poll_404 = poll_404
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return sandbox, worker


@pytest.fixture()
def bridge(monkeypatch):
    sandbox, worker = _make()
    sandbox_bridge.SANDBOX_URL = f"http://127.0.0.1:{sandbox.server_port}"
    sandbox_bridge.WORKER_URL = f"http://127.0.0.1:{worker.server_port}"
    sandbox_bridge.WORKER_TOKEN = "tok"
    sandbox_bridge.SANDBOX_TOKEN = ""
    sandbox_bridge.GITHUB_TOKEN = ""
    sandbox_bridge.PROGRESS_POLL = 0.01
    sandbox_bridge.MAX_OUTPUT = 100000
    yield sandbox, worker
    for server in (sandbox, worker):
        server.shutdown()
        server.server_close()


def test_async_exec_streams_progress_and_final_result(bridge):
    sandbox, worker = bridge
    sandbox.poll_states = [
        {"done": False, "stdout": "step 1\n", "stderr": ""},
        {"done": False, "stdout": "step 1\nstep 2\n", "stderr": ""},
    ]
    sandbox.poll_states_final = {"done": True, "exit_code": 0, "timed_out": False,
                                 "stdout": "step 1\nstep 2\n42", "stderr": ""}
    code, output = sandbox_bridge.run_job(sandbox.job)
    assert code == 0 and "42" in output
    assert sandbox.exec_requests and sandbox.exec_requests[0]["async"] is True
    assert len(worker.progress) >= 2
    assert "step 1" in worker.progress[0]["output"]
    assert "42" in worker.progress[-1]["output"]


def test_duplicate_snapshots_are_not_reported(bridge):
    sandbox, worker = bridge
    sandbox.poll_states = [
        {"done": False, "stdout": "same\n", "stderr": ""},
        {"done": False, "stdout": "same\n", "stderr": ""},
    ]
    sandbox_bridge.run_job(sandbox.job)
    snapshots = [p["output"] for p in worker.progress]
    assert snapshots.count("same") == 1


def test_failed_execution_reports_error(bridge):
    sandbox, worker = bridge
    sandbox.poll_states_final = {"done": True, "exit_code": 2, "timed_out": False,
                                 "stdout": "", "stderr": "ValueError: boom"}
    code, output = sandbox_bridge.run_job(sandbox.job)
    assert code == 2 and "boom" in output
    assert "ValueError" in output


def test_stale_execution_is_reported_as_lost(bridge):
    sandbox, worker = bridge
    sandbox.poll_404 = True
    code, output = sandbox_bridge.run_job(sandbox.job)
    assert code == 1
    assert "lost the execution" in output


def test_async_rejection_falls_back_to_sync(bridge):
    sandbox, worker = bridge
    sandbox.reject_async = True
    code, output = sandbox_bridge.run_job(sandbox.job)
    assert code == 0 and output.strip() == "42"
    assert sandbox.exec_requests == []
    assert sandbox.sync_requests == 1


def test_unreachable_sandbox_propagates_to_main_handler(monkeypatch):
    sandbox_bridge.SANDBOX_URL = "http://127.0.0.1:9"
    sandbox_bridge.WORKER_TOKEN = "tok"
    with pytest.raises(OSError):
        sandbox_bridge._exec("aabbccddeeff0011", "echo hi", 5)


def test_poll_network_failure_is_reported_not_hung(bridge, monkeypatch):
    sandbox, worker = bridge
    monkeypatch.setattr(sandbox_bridge, "POLL_GRACE_SECONDS", 0.03)

    def failing_poll(sid, exec_id):
        raise OSError("connection reset")

    monkeypatch.setattr(sandbox_bridge, "_poll_exec", failing_poll)
    code, output = sandbox_bridge.run_job(sandbox.job)
    assert code == 1 and "sandbox lost" in output


def test_transient_poll_failures_do_not_kill_the_job(bridge, monkeypatch):
    sandbox, worker = bridge
    calls = {"n": 0}
    original = sandbox_bridge._poll_exec

    def flaky_poll(sid, exec_id):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise OSError("connection reset")
        return original(sid, exec_id)

    monkeypatch.setattr(sandbox_bridge, "_poll_exec", flaky_poll)
    code, output = sandbox_bridge.run_job(sandbox.job)
    assert code == 0 and "42" in output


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


def _running_job(session_factory, task_id="pg-1") -> str:
    with session_factory() as session:
        session.add(Task(id=task_id, prompt="شغّل سكربت", status="sandbox_wait",
                         recommended_executor="gemini", created_at=1.0, max_attempts=3,
                         drive_artifacts=[], sandbox=True))
        job = task_service.create_sandbox_job(session, task_id, "print(1)")
        job.status = "running"
        job.attempt_count = 1
        session.commit()
        return job.id


def test_progress_endpoint_stores_partial_output(client, session_factory):
    job_id = _running_job(session_factory)
    response = client.post("/api/worker/sandbox/progress",
                           headers={"X-Worker-Token": "test-worker-token"},
                           json={"job_id": job_id, "output": "خطوة 1\n", "worker_id": "w1"})
    assert response.status_code == 200
    with session_factory() as session:
        assert "خطوة 1" in session.get(SandboxJob, job_id).partial_output


def test_progress_replaces_snapshots_instead_of_stacking(client, session_factory):
    job_id = _running_job(session_factory)
    headers = {"X-Worker-Token": "test-worker-token"}
    for chunk in ("snap one", "snap one\nsnap two"):
        client.post("/api/worker/sandbox/progress", headers=headers,
                    json={"job_id": job_id, "output": chunk})
    with session_factory() as session:
        partial = session.get(SandboxJob, job_id).partial_output
    assert "snap two" in partial and "snap one" in partial
    assert partial.count("snap two") == 1


def test_progress_rejected_without_token(client, session_factory):
    job_id = _running_job(session_factory)
    assert client.post("/api/worker/sandbox/progress",
                       json={"job_id": job_id, "output": "x"}).status_code == 401
    assert client.post("/api/worker/sandbox/progress",
                       headers={"X-Worker-Token": "wrong"},
                       json={"job_id": job_id, "output": "x"}).status_code == 401


def test_progress_for_unknown_or_finished_job_is_404(client, session_factory):
    headers = {"X-Worker-Token": "test-worker-token"}
    assert client.post("/api/worker/sandbox/progress", headers=headers,
                       json={"job_id": "nope", "output": "x"}).status_code == 404
    job_id = _running_job(session_factory, "pg-2")
    with session_factory() as session:
        job = session.get(SandboxJob, job_id)
        job.status = "completed"
        session.commit()
    assert client.post("/api/worker/sandbox/progress", headers=headers,
                       json={"job_id": job_id, "output": "x"}).status_code == 404


def test_progress_capped_at_max_output_chars(client, session_factory, monkeypatch):
    monkeypatch.setenv("SANDBOX_MAX_OUTPUT_CHARS", "1500")
    job_id = _running_job(session_factory, "pg-3")
    client.post("/api/worker/sandbox/progress",
                headers={"X-Worker-Token": "test-worker-token"},
                json={"job_id": job_id, "output": "x" * 5000})
    with session_factory() as session:
        assert len(session.get(SandboxJob, job_id).partial_output) <= 1500


def test_partial_output_visible_in_chat_thread(client, session_factory):
    from fastapi.testclient import TestClient

    cid = client.post("/api/conversations", json={}).json()["id"]
    sent = client.post(f"/api/conversations/{cid}/messages",
                       json={"text": "شغّل سكربت بايثون", "sandbox": True}).json()
    task_id = sent["task"]["id"]
    with session_factory() as session:
        task = session.get(Task, task_id)
        job = task_service.create_sandbox_job(session, task_id, "print(1)")
        job.status = "running"
        job.attempt_count = 1
        job.partial_output = "تحميل المكتبات…"
        task.status = "sandbox_wait"
        session.commit()

    thread = client.get(f"/api/conversations/{cid}").json()
    sandbox_job = thread["messages"][-1]["task"]["sandbox_job"]
    assert sandbox_job["partial_output"] == "تحميل المكتبات…"


def test_claim_clears_stale_partial_output(client, session_factory):
    job_id = _running_job(session_factory, "pg-4")
    with session_factory() as session:
        job = session.get(SandboxJob, job_id)
        job.partial_output = "old attempt"
        job.status = "queued"
        session.commit()
    client.post("/api/worker/sandbox/claim",
                headers={"X-Worker-Token": "test-worker-token"},
                json={"worker_id": "w2"})
    with session_factory() as session:
        job = session.get(SandboxJob, job_id)
        assert job.status == "running"
        assert job.partial_output is None
