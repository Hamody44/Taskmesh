"""AI fast path: explanation-only messages execute immediately without the
worker queue, never create a SandboxJob, and stream partial tokens over SSE.
Sandbox requests are untouched; busy executors fall back to the queue."""
from __future__ import annotations

import json
import threading
import time

import pytest

from app import fastpath, worker
from app.conversations import create_conversation
from app.http_client import ProviderError
from app.models import SandboxJob, Task


@pytest.fixture()
def fast_enabled(monkeypatch):
    monkeypatch.setenv("ENABLE_AI_FAST_PATH", "true")
    monkeypatch.setattr(
        "app.tasks.recommend_executor",
        lambda task_id, prompt: type("R", (), {"provider": "gemini", "model": "m"})(),
    )
    return None


@pytest.fixture()
def fake_executors(monkeypatch):
    """Every executor returns a fixed answer; calls are recorded."""
    calls: list[str] = []
    lock = threading.Lock()

    def fake(prompt, model=None):
        with lock:
            calls.append(prompt)
        return "هذه إجابة تجريبية"

    for name in ("gemini", "cloudflare", "openrouter"):
        monkeypatch.setitem(worker.EXECUTE, name, fake)

    def fake_stream(prompt, model=None):
        yield "هذه "
        yield "إجابة تجريبية"

    from app import executors

    for name in ("gemini", "cloudflare", "openrouter"):
        monkeypatch.setitem(executors.STREAM_EXECUTORS, name, fake_stream)
    return calls


def _wait_terminal(session_factory, task_id, timeout=5.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with session_factory() as session:
            task = session.get(Task, task_id)
            if task is not None and task.status in ("completed", "failed"):
                return task.status
        time.sleep(0.05)
    raise AssertionError("fast-path task did not finish in time")


def test_intent_mode_ai_only_and_sandbox():
    from app.intent import classify_intent

    assert classify_intent("اشرح لي أمر blender -b --python-console")["mode"] == "ai_only"
    assert classify_intent("Explain what git clone does.")["mode"] == "ai_only"
    assert classify_intent("شغّل أمر blender")["mode"] == "sandbox"
    assert classify_intent("Run blender -b scene.blend --render-frame 1")["mode"] == "sandbox"


def test_explanation_uses_fast_path_and_skips_queue(client, session_factory,
                                                    fake_executors):
    created = client.post("/api/conversations", json={"title": "شرح"})
    cid = created.json()["id"]
    sent = client.post(
        f"/api/conversations/{cid}/messages",
        json={"text": "اشرح لي أمر blender -b --python-console"},
    )
    assert sent.status_code == 201
    body = sent.json()
    assert body["task"]["sandbox"] is False
    assert body["task"]["status"] in (fastpath.FAST_STATUS, "running")

    status = _wait_terminal(session_factory, body["task"]["id"])
    assert status == "completed"
    with session_factory() as session:
        task = session.get(Task, body["task"]["id"])
        assert task.result == "هذه إجابة تجريبية"
        assert session.query(SandboxJob).filter_by(task_id=task.id).count() == 0


def test_sandbox_request_stays_on_worker_queue(client, session_factory,
                                               fake_executors):
    created = client.post("/api/conversations", json={"title": "تنفيذ"})
    cid = created.json()["id"]
    sent = client.post(
        f"/api/conversations/{cid}/messages", json={"text": "شغّل أمر blender"}
    )
    assert sent.status_code == 201
    body = sent.json()
    assert body["task"]["sandbox"] is True
    assert body["task"]["status"] == "queued"


def test_busy_executor_falls_back_to_queue(client, session_factory,
                                           fake_executors, monkeypatch):
    monkeypatch.setattr("app.tasks.reserve_executor", lambda *a, **k: None)
    created = client.post("/api/conversations", json={"title": "مشغول"})
    cid = created.json()["id"]
    sent = client.post(
        f"/api/conversations/{cid}/messages", json={"text": "اشرح لي أمر blender"}
    )
    assert sent.status_code == 201
    task_id = sent.json()["task"]["id"]

    deadline = time.time() + 3.0
    status = None
    while time.time() < deadline:
        with session_factory() as session:
            current = session.get(Task, task_id)
            status = current.status
            if status == "queued":
                break
        time.sleep(0.05)
    assert status == "queued"


def test_fast_path_failure_retries_through_queue(client, session_factory,
                                                 fake_executors, monkeypatch):
    def flaky(prompt, model=None):
        raise ProviderError("Temporary network error: ReadError", retryable=True)

    def flaky_stream(prompt, model=None):
        raise ProviderError("Temporary network error: ReadError", retryable=True)
        yield  # pragma: no cover

    from app import executors

    for name in ("gemini", "cloudflare", "openrouter"):
        monkeypatch.setitem(worker.EXECUTE, name, flaky)
        monkeypatch.setitem(executors.STREAM_EXECUTORS, name, flaky_stream)
    created = client.post("/api/conversations", json={"title": "فشل"})
    cid = created.json()["id"]
    sent = client.post(
        f"/api/conversations/{cid}/messages", json={"text": "اشرح لي أمر blender"}
    )
    assert sent.status_code == 201
    task_id = sent.json()["task"]["id"]

    deadline = time.time() + 5.0
    status = None
    while time.time() < deadline:
        with session_factory() as session:
            current = session.get(Task, task_id)
            status = current.status
            if status not in ("running", fastpath.FAST_STATUS):
                break
        time.sleep(0.05)
    assert status in ("retry_wait", "failed")


def test_partial_buffer_records_and_drops():
    fastpath.record_chunk("t-1", "مرحبا ")
    fastpath.record_chunk("t-1", "بالعالم")
    assert fastpath.partial_text("t-1") == "مرحبا بالعالم"
    fastpath.drop("t-1")
    assert fastpath.partial_text("t-1") == ""


def test_stream_sse_parses_chunks(monkeypatch):
    from app.http_client import stream_sse

    payload = [
        'data: {"choices":[{"delta":{"content":"مرحبا"}}]}',
        "",
        "event: ping",
        'data: {"choices":[{"delta":{"content":" بالعالم"}}]}',
        "data: [DONE]",
    ]

    class FakeResponse:
        status_code = 200
        headers: dict = {}

        def iter_lines(self):
            for line in payload:
                yield line

    import httpx

    class FakeStream:
        def __init__(self):
            self.status_code = 200
            self.headers = {}

        def __enter__(self):
            return FakeResponse()

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(httpx, "stream", lambda *a, **k: FakeStream())
    chunks = list(stream_sse("https://example.invalid", {}))
    assert chunks == [
        {"choices": [{"delta": {"content": "مرحبا"}}]},
        {"choices": [{"delta": {"content": " بالعالم"}}]},
    ]


def test_stream_openrouter_requires_free_model():
    from app.executors import stream_openrouter

    with pytest.raises(ProviderError) as exc:
        list(stream_openrouter("مرحبا", "paid-model"))
    assert "free" in str(exc.value)


@pytest.fixture()
def client(session_factory, fast_enabled, fake_executors, monkeypatch):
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


def test_sse_stream_endpoint_partial_and_done(client, session_factory):
    created = client.post("/api/conversations", json={"title": "بث"})
    cid = created.json()["id"]
    sent = client.post(
        f"/api/conversations/{cid}/messages", json={"text": "اشرح لي أمر blender"}
    )
    assert sent.status_code == 201
    body = sent.json()
    task_id = body["task"]["id"]
    assert body["task"]["sandbox"] is False

    _wait_terminal(session_factory, task_id)

    events: list[tuple[str, dict]] = []
    with client.stream(
        "GET", f"/api/conversations/{cid}/messages/{body['message_id']}/stream"
    ) as response:
        assert response.status_code == 200
        current_event = None
        for line in response.iter_lines():
            line = line.strip()
            if line.startswith("event:"):
                current_event = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and current_event:
                events.append((current_event, json.loads(line[5:].strip())))

    names = [name for name, _ in events]
    assert "done" in names
    done = dict(events)["done"]
    assert done["status"] == "completed"
    assert done["result"] == "هذه إجابة تجريبية"
    partials = [data for name, data in events if name == "partial"]
    assert any("إجابة" in p["text"] for p in partials)


def test_stream_rejects_sandbox_task(client, session_factory):
    created = client.post("/api/conversations", json={"title": "ساندبوكس"})
    cid = created.json()["id"]
    sent = client.post(
        f"/api/conversations/{cid}/messages", json={"text": "شغّل أمر blender"}
    )
    assert sent.status_code == 201
    body = sent.json()
    response = client.get(
        f"/api/conversations/{cid}/messages/{body['message_id']}/stream"
    )
    assert response.status_code == 409


def test_stream_unknown_message(client):
    created = client.post("/api/conversations", json={"title": "مفقود"})
    cid = created.json()["id"]
    response = client.get(
        f"/api/conversations/{cid}/messages/00000000-0000-0000-0000-000000000000/stream"
    )
    assert response.status_code == 404
