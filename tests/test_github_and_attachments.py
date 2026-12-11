"""Tests for the two submission features: file attachments on creation and
the GitHub connector (read context + write result). All connector calls are
mocked; no real GitHub, Drive, or provider requests are made."""
from __future__ import annotations

import base64
import threading

import pytest
from fastapi.testclient import TestClient

from app import github_connector, tasks as task_service
from app.main import app
from app.models import Task
from app.routing import RoutingDecision


@pytest.fixture()
def client(session_factory, monkeypatch):
    from app.db import get_session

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
        lambda task_id, prompt: RoutingDecision("gemini", "gemini-2.0-flash", "test"),
    )
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_session, None)


def _github_read(monkeypatch, files: dict[str, str]):
    def fake_read_file(repo, path, ref=None):
        if path not in files:
            raise github_connector.GitHubError(f"missing: {path}")
        return files[path]

    monkeypatch.setattr(github_connector, "read_file", fake_read_file)


# ---------- Feature 1: attach a file at submission ----------

def test_create_with_text_file_appends_content_and_saves_artifact(client, session_factory, monkeypatch):
    uploaded: list[str] = []

    def fake_upload(task_id, local_path, factory=None):
        uploaded.append(task_id)
        return {"id": "drive-1", "name": "notes.txt", "webViewLink": "https://drive.example/1"}

    monkeypatch.setattr(task_service, "upload_task_artifact", fake_upload)

    response = client.post(
        "/api/tasks/with-file",
        data={"prompt": "لخّص محتوى الملف"},
        files={"file": ("notes.txt", "سطر أول\nسطر ثانٍ", "text/plain")},
    )
    assert response.status_code == 201
    body = response.json()
    assert "سطر أول" in body["prompt"]
    assert "notes.txt" in body["prompt"]
    assert uploaded == [body["id"]]


def test_create_with_binary_file_notes_it_without_content(client, monkeypatch):
    monkeypatch.setattr(task_service, "upload_task_artifact", lambda *a, **k: {"id": "x", "name": "f", "webViewLink": ""})
    response = client.post(
        "/api/tasks/with-file",
        data={"prompt": "وصف المرفق"},
        files={"file": ("blob.bin", b"\x00\x01\x02\xff", "application/octet-stream")},
    )
    assert response.status_code == 201
    assert "blob.bin" in response.json()["prompt"]
    assert "\x00\x01" not in response.json()["prompt"]


def test_create_with_oversized_text_file_is_rejected(client, monkeypatch):
    monkeypatch.setenv("MAX_PROMPT_CHARS", "100")
    response = client.post(
        "/api/tasks/with-file",
        data={"prompt": "مهمة"},
        files={"file": ("big.txt", "x" * 5000, "text/plain")},
    )
    assert response.status_code == 413


def test_create_with_file_requires_prompt(client):
    response = client.post(
        "/api/tasks/with-file",
        data={"prompt": "   "},
        files={"file": ("a.txt", "hi", "text/plain")},
    )
    assert response.status_code == 422


def test_create_with_file_still_succeeds_when_drive_fails(client, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("drive down")

    monkeypatch.setattr(task_service, "upload_task_artifact", boom)
    response = client.post(
        "/api/tasks/with-file",
        data={"prompt": "مهمة مع ملف"},
        files={"file": ("a.txt", "hello", "text/plain")},
    )
    assert response.status_code == 201
    assert "hello" in response.json()["prompt"]


# ---------- Feature 2: GitHub connector ----------

def test_github_status_endpoint_reflects_configuration(client, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "fake-token")
    assert client.get("/api/github/status").json() == {"configured": True}
    monkeypatch.setenv("GITHUB_TOKEN", "")
    assert client.get("/api/github/status").json() == {"configured": False}


def test_validate_repo_and_path():
    assert github_connector.validate_repo("owner/repo-name.js") == "owner/repo-name.js"
    with pytest.raises(github_connector.GitHubError):
        github_connector.validate_repo("just-a-name")
    with pytest.raises(github_connector.GitHubError):
        github_connector.validate_repo("../etc/passwd")
    assert github_connector.validate_path("src/app/main.py") == "src/app/main.py"
    with pytest.raises(github_connector.GitHubError):
        github_connector.validate_path("../secrets")
    assert github_connector.validate_path("/absolute/path") == "absolute/path"


def test_read_file_decodes_base64(monkeypatch):
    def fake_request_json(method, url, payload=None, headers=None, timeout=30.0):
        assert method == "GET"
        return {"encoding": "base64",
                "content": base64.b64encode("مرحبا".encode("utf-8")).decode("ascii")}

    monkeypatch.setattr(github_connector, "request_json", fake_request_json)
    monkeypatch.setenv("GITHUB_TOKEN", "fake-token")
    assert github_connector.read_file("owner/repo", "docs/a.md") == "مرحبا"


def test_read_file_requires_token(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "")
    with pytest.raises(github_connector.GitHubNotConfigured):
        github_connector.read_file("owner/repo", "a.md")


def test_write_file_uses_sha_for_existing_file(monkeypatch):
    calls: list[tuple[str, dict]] = []

    def fake_request_json(method, url, payload=None, headers=None, timeout=30.0):
        calls.append((method, payload or {}))
        if method == "GET":
            return {"sha": "abc123", "encoding": "base64", "content": ""}
        return {"sha": "def456", "commit": {"html_url": "https://github.test/commit/1"}}

    monkeypatch.setattr(github_connector, "request_json", fake_request_json)
    monkeypatch.setenv("GITHUB_TOKEN", "fake-token")
    info = github_connector.write_file("owner/repo", "out/result.md", "النتيجة", "msg")
    assert info["html_url"] == "https://github.test/commit/1"
    put_payload = calls[-1][1]
    assert put_payload["sha"] == "abc123"
    assert base64.b64decode(put_payload["content"]).decode("utf-8") == "النتيجة"


def test_create_task_with_github_fields_injects_read_context(client, session_factory, monkeypatch):
    _github_read(monkeypatch, {"README.md": "# المشروع"})
    response = client.post("/api/tasks", json={
        "prompt": "لخّص المشروع",
        "github_repo": "owner/repo",
        "github_read_paths": ["README.md"],
        "github_write_path": "out/summary.md",
    })
    assert response.status_code == 201
    body = response.json()
    assert "# المشروع" in body["prompt"]
    assert body["github_repo"] == "owner/repo"
    assert body["github_write_path"] == "out/summary.md"
    with session_factory() as session:
        task = session.get(Task, body["id"])
        assert task.github_repo == "owner/repo"
        assert task.github_read_paths == ["README.md"]


def test_create_task_github_fields_require_repo(client):
    response = client.post("/api/tasks", json={
        "prompt": "مهمة",
        "github_write_path": "out/x.md",
    })
    assert response.status_code == 422


def test_create_task_invalid_repo_is_rejected(client):
    response = client.post("/api/tasks", json={
        "prompt": "مهمة",
        "github_repo": "not-a-repo",
    })
    assert response.status_code in (400, 422)


def test_read_context_failure_becomes_note_not_error(client, monkeypatch):
    def fail(*args, **kwargs):
        raise github_connector.GitHubError("تعذر القراءة")

    monkeypatch.setattr(github_connector, "read_file", fail)
    response = client.post("/api/tasks", json={
        "prompt": "مهمة",
        "github_repo": "owner/repo",
        "github_read_paths": ["missing.md"],
    })
    assert response.status_code == 201
    assert "تعذر قراءة" in response.json()["prompt"]


# ---------- write-on-completion with retry ----------

def test_completed_task_with_write_path_is_pushed(session_factory, monkeypatch):
    from app import worker

    pushes: list[tuple[str, str]] = []

    def fake_write(repo, path, content, message, branch=None):
        pushes.append((repo, path))
        return {"commit_sha": "s", "html_url": "https://github.test/c/1"}

    monkeypatch.setattr(github_connector, "write_file", fake_write)
    monkeypatch.setitem(worker.EXECUTE, "gemini", lambda prompt, model=None: "النتيجة")
    for other in ("cloudflare", "openrouter"):
        monkeypatch.setitem(
            worker.EXECUTE, other,
            lambda prompt, model=None: (_ for _ in ()).throw(AssertionError("must not run")),
        )

    with session_factory() as session:
        session.add(Task(id="gh-1", prompt="مهمة", status="queued",
                         recommended_executor="gemini", created_at=1.0, max_attempts=3,
                         drive_artifacts=[], github_repo="owner/repo",
                         github_read_paths=[], github_write_path="out/result.md"))
        session.commit()

    active: dict[str, threading.Thread] = {}
    worker.run_dispatch_cycle(session_factory, active, threading.Lock())
    for thread in list(active.values()):
        thread.join(timeout=10)

    assert ("owner/repo", "out/result.md") in pushes
    with session_factory() as session:
        task = session.get(Task, "gh-1")
        assert task.github_status == "saved"
        assert task.github_link == "https://github.test/c/1"


def test_failed_github_push_retries_storage_not_model(session_factory, monkeypatch):
    from app import worker

    model_calls: list[str] = []

    def fake_gemini(prompt, model=None):
        model_calls.append(prompt)
        return "النتيجة"

    monkeypatch.setitem(worker.EXECUTE, "gemini", fake_gemini)

    attempts: list[int] = []

    def failing_write(repo, path, content, message, branch=None):
        attempts.append(1)
        raise github_connector.GitHubError("500 from GitHub")

    monkeypatch.setattr(github_connector, "write_file", failing_write)

    with session_factory() as session:
        session.add(Task(id="gh-2", prompt="مهمة", status="queued",
                         recommended_executor="gemini", created_at=1.0, max_attempts=3,
                         drive_artifacts=[], github_repo="owner/repo",
                         github_read_paths=[], github_write_path="out/result.md"))
        session.commit()

    active: dict[str, threading.Thread] = {}
    worker.run_dispatch_cycle(session_factory, active, threading.Lock())
    for thread in list(active.values()):
        thread.join(timeout=10)

    assert len(model_calls) == 1
    with session_factory() as session:
        task = session.get(Task, "gh-2")
        assert task.github_status == "pending"
        assert task.github_error is not None
        assert task.github_next_attempt_at is not None

    # Later cycles retry the push (due retry), not the model call.
    with session_factory() as session:
        task = session.get(Task, "gh-2")
        task.github_next_attempt_at = 0.0
        session.commit()
    worker.process_pending_github_uploads(session_factory)
    assert len(model_calls) == 1
    assert len(attempts) == 2


def test_completed_task_without_github_fields_is_never_pushed(session_factory, monkeypatch):
    from app import worker

    def unexpected_write(*args, **kwargs):
        raise AssertionError("must not push without repo/write path")

    monkeypatch.setattr(github_connector, "write_file", unexpected_write)

    with session_factory() as session:
        session.add(Task(id="gh-3", prompt="مهمة", status="completed", executor="gemini",
                         result="نتيجة", recommended_executor="gemini", created_at=1.0,
                         max_attempts=3, drive_artifacts=[]))
        session.commit()

    worker.process_pending_github_uploads(session_factory)
