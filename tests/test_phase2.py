"""Phase 2: per-message controls through the fast path and idempotent message
submission (a retried request_id returns the original message instead of
spawning a duplicate task)."""
from __future__ import annotations

import time

import pytest

from app import fastpath, worker
from app.models import Message, SandboxJob, Task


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
    calls: list[tuple[str, str | None]] = []
    lock = __import__("threading").Lock()

    def fake(prompt, model=None):
        with lock:
            calls.append((prompt[:20], model))
        return "هذه إجابة تجريبية"

    for name in ("gemini", "cloudflare", "openrouter"):
        monkeypatch.setitem(worker.EXECUTE, name, fake)

    from app import executors

    def fake_stream(prompt, model=None):
        yield "هذه إجابة تجريبية"

    for name in ("gemini", "cloudflare", "openrouter"):
        monkeypatch.setitem(executors.STREAM_EXECUTORS, name, fake_stream)
    return calls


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


def _wait_terminal(session_factory, task_id, timeout=5.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with session_factory() as session:
            task = session.get(Task, task_id)
            if task is not None and task.status in ("completed", "failed"):
                return task.status
        time.sleep(0.05)
    raise AssertionError("task did not finish in time")


def test_duplicate_request_id_returns_original(client, session_factory):
    created = client.post("/api/conversations", json={"title": "تكرار"})
    cid = created.json()["id"]
    first = client.post(
        f"/api/conversations/{cid}/messages",
        json={"text": "اشرح لي أمر blender", "request_id": "req-1"},
    )
    assert first.status_code == 201
    assert first.json()["duplicate"] is False

    retry = client.post(
        f"/api/conversations/{cid}/messages",
        json={"text": "اشرح لي أمر blender", "request_id": "req-1"},
    )
    assert retry.status_code in (200, 201)
    assert retry.json()["duplicate"] is True
    assert retry.json()["message_id"] == first.json()["message_id"]
    assert retry.json()["task"]["id"] == first.json()["task"]["id"]

    with session_factory() as session:
        count = session.query(Message).filter_by(conversation_id=cid).count()
        tasks = session.query(Task).filter_by(conversation_id=cid).count()
        assert count == 1
        assert tasks == 1


def test_same_text_new_request_id_creates_new_task(client):
    created = client.post("/api/conversations", json={"title": "نصوص"})
    cid = created.json()["id"]
    one = client.post(
        f"/api/conversations/{cid}/messages",
        json={"text": "اشرح لي git rebase", "request_id": "req-a"},
    )
    two = client.post(
        f"/api/conversations/{cid}/messages",
        json={"text": "اشرح لي git rebase", "request_id": "req-b"},
    )
    assert one.json()["message_id"] != two.json()["message_id"]
    assert one.json()["task"]["id"] != two.json()["task"]["id"]


def test_no_request_id_never_dedupes(client):
    created = client.post("/api/conversations", json={"title": "بدون مفتاح"})
    cid = created.json()["id"]
    one = client.post(f"/api/conversations/{cid}/messages", json={"text": "اشرح لي git stash"})
    two = client.post(f"/api/conversations/{cid}/messages", json={"text": "اشرح لي git stash"})
    assert one.json()["duplicate"] is False
    assert two.json()["duplicate"] is False
    assert one.json()["message_id"] != two.json()["message_id"]


def test_forced_ai_only_executes_execution_request_fast(client, session_factory,
                                                        fake_executors):
    created = client.post("/api/conversations", json={"title": "فرض ذكاء"})
    cid = created.json()["id"]
    sent = client.post(
        f"/api/conversations/{cid}/messages",
        json={"text": "شغّل أمر blender", "execution_mode": "ai_only"},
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


def test_forced_sandbox_keeps_plan_and_queue(client, session_factory):
    created = client.post("/api/conversations", json={"title": "فرض تنفيذ"})
    cid = created.json()["id"]
    sent = client.post(
        f"/api/conversations/{cid}/messages",
        json={"text": "اشرح لي أمر blender", "execution_mode": "sandbox"},
    )
    assert sent.status_code == 201
    body = sent.json()
    assert body["task"]["sandbox"] is True
    assert body["task"]["status"] == "queued"
    assert body["plan"] is not None
    assert body["duplicate"] is False


def test_unknown_provider_rejected(client):
    created = client.post("/api/conversations", json={"title": "مزوّد"})
    cid = created.json()["id"]
    sent = client.post(
        f"/api/conversations/{cid}/messages",
        json={"text": "اشرح لي git log", "model_mode": "unknown-provider"},
    )
    assert sent.status_code == 422


def test_requested_provider_pinned_through_fast_path(client, session_factory,
                                                     fake_executors):
    created = client.post("/api/conversations", json={"title": "تثبيت"})
    cid = created.json()["id"]
    sent = client.post(
        f"/api/conversations/{cid}/messages",
        json={"text": "اشرح لي git cherry-pick", "model_mode": "openrouter"},
    )
    assert sent.status_code == 201
    body = sent.json()
    assert body["task"]["requested_provider"] == "openrouter"

    status = _wait_terminal(session_factory, body["task"]["id"])
    assert status == "completed"
    with session_factory() as session:
        task = session.get(Task, body["task"]["id"])
        assert task.executor == "openrouter"


def test_duplicate_with_file_skips_reupload(client, session_factory):
    created = client.post("/api/conversations", json={"title": "ملف"})
    cid = created.json()["id"]
    payload = {"text": "اشرح هذا الملف", "request_id": "file-req-1"}
    first = client.post(
        f"/api/conversations/{cid}/messages/with-file",
        data=payload,
        files={"file": ("a.txt", b"hello", "text/plain")},
    )
    assert first.status_code == 201
    assert first.json()["duplicate"] is False

    retry = client.post(
        f"/api/conversations/{cid}/messages/with-file",
        data=payload,
        files={"file": ("a.txt", b"hello", "text/plain")},
    )
    assert retry.json()["duplicate"] is True
    assert retry.json()["message_id"] == first.json()["message_id"]


def test_missing_column_added_on_legacy_db(tmp_path, monkeypatch):
    """A pre-0013 database (messages without request_id) is upgraded in place
    by init_db, including the unique idempotency index."""
    import sqlalchemy

    url = f"sqlite:///{tmp_path}/legacy.db"
    engine = sqlalchemy.create_engine(url)
    with engine.begin() as connection:
        connection.execute(sqlalchemy.text(
            "CREATE TABLE messages (id VARCHAR(36) PRIMARY KEY, "
            "conversation_id VARCHAR(36), role VARCHAR(12), text TEXT, "
            "task_id VARCHAR(36), created_at FLOAT)"
        ))
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setattr("app.db._engine", None)
    monkeypatch.setattr("app.db._session_factory", None)

    from app.db import init_db

    init_db()

    with engine.begin() as connection:
        connection.execute(sqlalchemy.text(
            "INSERT INTO messages (id, conversation_id, role, text, created_at, request_id) "
            "VALUES ('m-1', 'c-1', 'user', 'نص', 1.0, 'req-legacy')"
        ))
    inspector = sqlalchemy.inspect(engine)
    indexes = {i["name"] for i in inspector.get_indexes("messages")}
    assert "ux_messages_conversation_request" in indexes
