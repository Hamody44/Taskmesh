"""Downloadable sandbox files: the bridge uploads output files after a
successful run, the workshop stores them, and the chat offers downloads."""
from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import sandbox_bridge
from app import tasks as task_service
from app.models import SandboxFile, Task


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


def _sandbox_task_with_job(session_factory, task_id="sf-1"):
    with session_factory() as session:
        session.add(Task(id=task_id, prompt="مهمة سكربت", status="sandbox_wait",
                         recommended_executor="gemini", created_at=1.0, max_attempts=3,
                         drive_artifacts=[], sandbox=True))
        job = task_service.create_sandbox_job(session, task_id, "print('x')")
        session.commit()
        return job.id


def _upload(client, job_id, filename="chart.png", data=b"\x89PNG fake"):
    return client.post("/api/worker/sandbox/files",
                       headers={"X-Worker-Token": "test-worker-token"},
                       json={"job_id": job_id, "filename": filename,
                             "content_b64": base64.b64encode(data).decode()})


def test_upload_store_serialize_and_download(client, session_factory):
    job_id = _sandbox_task_with_job(session_factory)
    response = _upload(client, job_id)
    assert response.status_code == 200
    file_id = response.json()["file_id"]
    with session_factory() as session:
        task_dict = task_service.serialize_task(session, session.get(Task, "sf-1"))
    assert [f["id"] for f in task_dict["sandbox_files"]] == [file_id]
    assert task_dict["sandbox_files"][0]["filename"] == "chart.png"
    assert task_dict["sandbox_files"][0]["kind"] == "image/png"
    downloaded = client.get(f"/api/files/{file_id}/download")
    assert downloaded.status_code == 200
    assert downloaded.content == b"\x89PNG fake"
    assert "chart.png" in downloaded.headers["content-disposition"]


def test_upload_requires_worker_token(client, session_factory):
    job_id = _sandbox_task_with_job(session_factory)
    assert client.post("/api/worker/sandbox/files", json={
        "job_id": job_id, "filename": "a.py",
        "content_b64": base64.b64encode(b"x").decode()}).status_code == 401
    assert client.post("/api/worker/sandbox/files",
                       headers={"X-Worker-Token": "wrong"}, json={
                           "job_id": job_id, "filename": "a.py",
                           "content_b64": base64.b64encode(b"x").decode()}).status_code == 401


def test_unknown_job_is_404(client):
    assert _upload(client, "no-such-job").status_code == 404


def test_disallowed_extension_rejected(client, session_factory):
    job_id = _sandbox_task_with_job(session_factory)
    response = _upload(client, job_id, filename="payload.exe")
    assert response.status_code == 400
    with session_factory() as session:
        assert task_service.serialize_task(session, session.get(Task, "sf-1"))["sandbox_files"] == []


def test_oversized_file_rejected(client, session_factory, monkeypatch):
    monkeypatch.setenv("SANDBOX_MAX_FILE_BYTES", "10")
    job_id = _sandbox_task_with_job(session_factory)
    assert _upload(client, job_id, data=b"0" * 100).status_code == 413


def test_same_filename_replaces_not_duplicates(client, session_factory):
    job_id = _sandbox_task_with_job(session_factory)
    _upload(client, job_id, filename="out.py", data=b"v1")
    _upload(client, job_id, filename="out.py", data=b"v2")
    with session_factory() as session:
        files = task_service.serialize_task(session, session.get(Task, "sf-1"))["sandbox_files"]
        assert len(files) == 1
        stored = session.get(SandboxFile, files[0]["id"])
        assert stored.data == b"v2"


def test_download_unknown_file_is_404(client):
    assert client.get("/api/files/missing-id/download").status_code == 404


# ---------- bridge side ----------

class FakeSandbox(BaseHTTPRequestHandler):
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
                return self._json(202, {"exec_id": "exec-1"})
            return self._json(200, {"exit_code": 0, "timed_out": False,
                                    "stdout": "42", "stderr": ""})
        return self._json(404, {"error": "not found"})

    def do_GET(self):
        if self.path.endswith("/files"):
            return self._json(200, {"files": self.server.files})
        if "/file?path=" in self.path:
            name = self.path.split("path=")[-1]
            data = self.server.file_bodies.get(name)
            if data is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if "/exec/exec-1" in self.path:
            return self._json(200, {"done": True, "exit_code": 0,
                                    "timed_out": False, "stdout": "42", "stderr": ""})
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
        if self.path == "/api/worker/sandbox/files":
            self.server.uploaded.append(payload)
            return self._json(200, {"ok": True})
        return self._json(200, {"status": "completed"})

    def log_message(self, *args):
        pass


@pytest.fixture()
def bridge(monkeypatch):
    sandbox = HTTPServer(("127.0.0.1", 0), FakeSandbox)
    worker = HTTPServer(("127.0.0.1", 0), FakeWorker)
    for server in (sandbox, worker):
        server.job = {"id": "j1", "task_id": "t1", "github_repo": None,
                      "github_branch": None, "script": "print(42)"}
        server.claimed = False
        server.uploaded = []
        server.files = []
        server.file_bodies = {}
        threading.Thread(target=server.serve_forever, daemon=True).start()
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


def test_bridge_uploads_output_files_after_success(bridge):
    sandbox, worker = bridge
    sandbox.files = [
        {"path": "chart.png", "size": 5},
        {"path": ".git/config", "size": 10},
        {"path": ".sandbox_script.py", "size": 9},
        {"path": "notes.txt", "size": 4},
        {"path": "virus.exe", "size": 3},
        {"path": "huge.blend", "size": 999_999_999},
    ]
    sandbox.file_bodies = {"chart.png": b"\x89PNG", "notes.txt": b"halb"}
    code, output = sandbox_bridge.run_job(sandbox.job)
    assert code == 0
    names = sorted(u["filename"] for u in worker.uploaded)
    assert names == ["chart.png", "notes.txt"]
    chart = next(u for u in worker.uploaded if u["filename"] == "chart.png")
    assert base64.b64decode(chart["content_b64"]) == b"\x89PNG"
    assert chart["job_id"] == "j1"


def test_bridge_file_upload_failure_does_not_fail_job(bridge, monkeypatch):
    sandbox, worker = bridge
    sandbox.files = [{"path": "chart.png", "size": 5}]
    sandbox.file_bodies = {"chart.png": b"\x89PNG"}

    def failing_worker(path, payload):
        raise OSError("workshop down")

    monkeypatch.setattr(sandbox_bridge, "_worker", failing_worker)
    code, output = sandbox_bridge.run_job(sandbox.job)
    assert code == 0 and "42" in output
