"""Interactive terminal endpoints: feature gate, proxying to ai-sandbox,
working-directory persistence, and session validation. The ai-sandbox side is
a local fake HTTP server; no real service is contacted."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

SESSIONS: dict[str, dict] = {}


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


class _FakeSandbox(BaseHTTPRequestHandler):
    def _json(self, code: int, obj: dict) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if self.path == "/sessions":
            sid = "abcdef0123456789"
            SESSIONS[sid] = {"cwd": None}
            return self._json(201, {"id": sid})
        if self.path.endswith("/exec"):
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            sid = self.path.split("/")[2]
            SESSIONS.setdefault(sid, {})["command"] = data.get("command")
            out = "hello\n"
            if "cat .terminal_cwd" in (data.get("command") or ""):
                SESSIONS[sid]["restored"] = True
            return self._json(200, {
                "exit_code": 0, "timed_out": False,
                "stdout": out, "stderr": "", "duration_ms": 12,
            })
        return self._json(404, {"error": "not found"})

    def do_GET(self) -> None:
        if ".terminal_cwd" in self.path:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            self.wfile.write(b"/work/sub\n")
            return
        return self._json(404, {"error": "not found"})

    def do_DELETE(self) -> None:
        if self.path.startswith("/sessions/"):
            sid = self.path.split("/")[2]
            SESSIONS.pop(sid, None)
            return self._json(200, {"deleted": True})
        return self._json(404, {"error": "not found"})

    def log_message(self, *args) -> None:
        pass


@pytest.fixture()
def terminal_client(client, monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _FakeSandbox)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("ENABLE_INTERACTIVE_TERMINAL", "true")
    monkeypatch.setenv("SANDBOX_URL", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("SANDBOX_TOKEN", "secret-sbx")
    SESSIONS.clear()
    yield client
    server.shutdown()
    server.server_close()


def test_terminal_disabled_by_default(client):
    response = client.post("/api/terminal/exec", json={"command": "ls"})
    assert response.status_code == 503
    assert "ENABLE_INTERACTIVE_TERMINAL" in response.json()["detail"]
    assert client.get("/api/terminal/status").json() == {"enabled": False}


def test_terminal_exec_proxies_to_sandbox(terminal_client):
    response = terminal_client.post("/api/terminal/exec", json={"command": "echo hi"})
    assert response.status_code == 200
    body = response.json()
    assert body["exit_code"] == 0
    assert "hello" in body["stdout"]
    assert body["session_id"] in SESSIONS
    assert body["cwd"] == "/work/sub"
    forwarded = SESSIONS[body["session_id"]]["command"]
    assert "echo hi" in forwarded


def test_terminal_preserves_working_directory(terminal_client):
    first = terminal_client.post("/api/terminal/exec", json={"command": "cd /work/sub"})
    assert first.status_code == 200
    assert "cat .terminal_cwd" in SESSIONS[first.json()["session_id"]]["command"]
    second = terminal_client.post(
        "/api/terminal/exec",
        json={"session_id": first.json()["session_id"], "command": "pwd"},
    )
    assert second.status_code == 200
    assert "cd \"$(cat .terminal_cwd" in SESSIONS[second.json()["session_id"]]["command"]


def test_terminal_rejects_bad_session_id(terminal_client):
    response = terminal_client.post(
        "/api/terminal/exec",
        json={"session_id": "../etc", "command": "ls"},
    )
    assert response.status_code == 422


def test_terminal_normalizes_sandbox_url(terminal_client, monkeypatch):
    from app import terminal

    url = terminal._base_url()
    assert url.startswith("http://127.0.0.1")

    bare = url.split("://", 1)[1]
    monkeypatch.setenv("SANDBOX_URL", bare + "/")
    assert terminal._base_url() == f"https://{bare}"


def test_terminal_new_and_delete_session(terminal_client):
    created = terminal_client.post("/api/terminal/session")
    assert created.status_code == 200
    sid = created.json()["session_id"]
    assert sid in SESSIONS
    deleted = terminal_client.delete(f"/api/terminal/session/{sid}")
    assert deleted.status_code == 200
    assert sid not in SESSIONS
