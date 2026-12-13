"""Chat conversations: creation, listing, threads, message→task linking,
context continuity between messages, and deletion. The coordinator is mocked;
no real model calls are made."""
from __future__ import annotations

import pytest

from app.models import Task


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


def test_create_list_and_thread(client):
    created = client.post("/api/conversations", json={"title": "تجربة"})
    assert created.status_code == 201
    cid = created.json()["id"]

    listing = client.get("/api/conversations").json()
    assert [c["id"] for c in listing] == [cid]
    assert listing[0]["title"] == "تجربة"

    empty = client.get(f"/api/conversations/{cid}").json()
    assert empty["messages"] == []

    sent = client.post(f"/api/conversations/{cid}/messages", json={"text": "اكتب لي قصيدة"})
    assert sent.status_code == 201
    assert sent.json()["task"]["status"] == "queued"

    thread = client.get(f"/api/conversations/{cid}").json()
    assert len(thread["messages"]) == 1
    assert thread["messages"][0]["text"] == "اكتب لي قصيدة"
    assert thread["messages"][0]["task_status"] == "queued"


def test_follow_up_carries_conversation_context(client, session_factory):
    cid = client.post("/api/conversations").json()["id"]
    first = client.post(f"/api/conversations/{cid}/messages",
                        json={"text": "ما عاصمة اليابان؟"}).json()
    first_task_id = first["task"]["id"]

    with session_factory() as session:
        task = session.get(Task, first_task_id)
        task.status = "completed"
        task.result = "عاصمة اليابان هي طوكيو."
        session.commit()

    second = client.post(f"/api/conversations/{cid}/messages",
                         json={"text": "وكم عدد سكانها؟"}).json()
    assert second["task"]["status"] == "queued"

    with session_factory() as session:
        prompt = session.get(Task, second["task"]["id"]).prompt
    assert "سياق المحادثة السابقة" in prompt
    assert "طوكيو" in prompt
    assert "وكم عدد سكانها؟" in prompt


def test_options_inherit_from_conversation(client, session_factory, monkeypatch):
    cid = client.post("/api/conversations").json()["id"]
    first = client.post(
        f"/api/conversations/{cid}/messages",
        json={"text": "راجع المستودع", "github_repo": "Hamody44/Taskmesh",
              "sandbox": True},
    )
    assert first.status_code == 201, first.text

    with session_factory() as session:
        task = session.get(Task, first.json()["task"]["id"])
        task.github_repo = "Hamody44/Taskmesh"
        task.github_branch = "workshop/full-replacement"
        task.sandbox = True
        session.commit()

    second = client.post(f"/api/conversations/{cid}/messages",
                         json={"text": "وماذا عن الاختبارات؟"})
    assert second.status_code == 201, second.text


def test_delete_conversation(client):
    cid = client.post("/api/conversations").json()["id"]
    client.post(f"/api/conversations/{cid}/messages", json={"text": "مرحبا"})
    assert client.delete(f"/api/conversations/{cid}").status_code == 200
    assert client.get(f"/api/conversations/{cid}").status_code == 404
    assert client.delete(f"/api/conversations/{cid}").status_code == 404


def test_message_with_file(client, session_factory):
    cid = client.post("/api/conversations").json()["id"]
    response = client.post(
        f"/api/conversations/{cid}/messages/with-file",
        data={"text": "اقرأ هذا الملف"},
        files={"file": ("notes.txt", "سطر من الملف".encode(), "text/plain")},
    )
    assert response.status_code == 201, response.text
    task_id = response.json()["task"]["id"]
    with session_factory() as session:
        assert "سطر من الملف" in session.get(Task, task_id).prompt


def test_empty_message_rejected(client):
    cid = client.post("/api/conversations").json()["id"]
    assert client.post(f"/api/conversations/{cid}/messages",
                       json={"text": "   "}).status_code == 422
