"""Retry, backoff, Retry-After, and Drive-upload-isolation tests."""
from __future__ import annotations

import pytest

from app import tasks as task_service
from app.http_client import parse_retry_after
from app.models import ProviderCooldown, Task


def _completed_task(session, result: str = "النتيجة النهائية") -> Task:
    task = Task(id="drive-task", prompt="المهمة", status="completed", result=result,
                created_at=1.0, max_attempts=3, drive_status="pending",
                drive_next_attempt_at=0.0, drive_artifacts=[])
    session.add(task)
    session.commit()
    return task


def test_transient_error_schedules_retry_with_backoff(session, monkeypatch):
    monkeypatch.setattr(task_service.random, "uniform", lambda a, b: 1.0)
    task = Task(id="retry-1", prompt="المهمة", status="running", created_at=1.0,
                attempt_count=1, max_attempts=3, drive_artifacts=[])
    session.add(task)
    session.commit()

    status, delay = task_service.finish_task(session, "retry-1", "gemini", None,
                                             "HTTP 503 from provider", retryable=True)
    session.refresh(task)
    assert status == "retry_wait"
    assert task.status == "retry_wait"
    assert task.next_attempt_at is not None
    assert task.next_attempt_at > task.created_at
    assert delay == pytest.approx(10.0)


def test_backoff_grows_exponentially(session, monkeypatch):
    monkeypatch.setattr(task_service.random, "uniform", lambda a, b: 1.0)
    for attempt, expected in [(1, 10.0), (2, 20.0), (3, 40.0)]:
        task = Task(id=f"retry-{attempt}", prompt="المهمة", status="running", created_at=1.0,
                    attempt_count=attempt, max_attempts=5, drive_artifacts=[])
        session.add(task)
        session.commit()
        _, delay = task_service.finish_task(session, task.id, "gemini", None, "err", retryable=True)
        assert delay == pytest.approx(expected)


def test_retry_after_is_honored(session):
    assert task_service.retry_delay(1, retry_after=500.0) >= 500.0
    assert task_service.retry_delay(3, retry_after=None) >= 10.0


def test_quota_error_sets_provider_cooldown_and_delays_retry(session, monkeypatch):
    monkeypatch.setattr(task_service.random, "uniform", lambda a, b: 1.0)
    task = Task(id="quota-1", prompt="المهمة", status="running", executor="gemini",
                created_at=1.0, attempt_count=1, max_attempts=3, drive_artifacts=[])
    session.add(task)
    session.commit()

    status, delay = task_service.finish_task(
        session, "quota-1", "gemini", None, "HTTP 429 rate limited",
        retryable=True, quota=True,
    )
    session.refresh(task)

    assert status == "retry_wait"
    cooldowns = task_service.active_cooldowns(session)
    assert "gemini" in cooldowns
    assert cooldowns["gemini"] > task_service.now()
    assert delay >= 300.0


def test_quota_cooldown_blocks_reservation_but_others_serve(session):
    session.add(ProviderCooldown(executor="gemini", until=task_service.now() + 9999))
    session.commit()

    task = Task(id="quota-2", prompt="المهمة", status="queued", created_at=1.0,
                max_attempts=3, drive_artifacts=[])
    session.add(task)
    session.commit()

    executor = task_service.reserve_executor(session, task.id, "gemini")
    assert executor is not None
    assert executor != "gemini"


def test_cooldown_expiry_releases_provider(session):
    session.add(ProviderCooldown(executor="gemini", until=task_service.now() - 1))
    session.commit()
    assert "gemini" not in task_service.active_cooldowns(session)


def test_http_429_is_classified_as_quota(monkeypatch):
    import pytest as _pytest
    from app import http_client

    class FakeResponse:
        status_code = 429
        headers = {"Retry-After": "120"}
        text = "rate limited"

        def json(self):
            return {}

    monkeypatch.setattr(http_client.httpx, "post", lambda *a, **k: FakeResponse())
    with _pytest.raises(http_client.ProviderError) as exc_info:
        http_client.post_json("https://example.com", {})
    assert exc_info.value.quota is True
    assert exc_info.value.retryable is True
    assert exc_info.value.retry_after == 120.0


def test_non_retryable_error_fails_immediately(session):
    task = Task(id="fail-1", prompt="المهمة", status="running", created_at=1.0,
                attempt_count=1, max_attempts=3, drive_artifacts=[])
    session.add(task)
    session.commit()
    status, _ = task_service.finish_task(session, "fail-1", "gemini", None,
                                         "invalid API key", retryable=False)
    session.refresh(task)
    assert status == "failed"
    assert task.next_attempt_at is None


def test_retryable_error_fails_at_max_attempts(session):
    task = Task(id="fail-2", prompt="المهمة", status="running", created_at=1.0,
                attempt_count=3, max_attempts=3, drive_artifacts=[])
    session.add(task)
    session.commit()
    status, _ = task_service.finish_task(session, "fail-2", "gemini", None,
                                         "HTTP 503", retryable=True)
    session.refresh(task)
    assert status == "failed"


def test_parse_retry_after_seconds_and_http_date():
    assert parse_retry_after("30") == 30.0
    assert parse_retry_after(None) is None
    assert parse_retry_after("not a date") is None
    value = parse_retry_after("Wed, 21 Oct 2099 07:28:00 GMT")
    assert value is not None and value > 0


def test_failed_drive_upload_retries_storage_never_the_model(session_factory, monkeypatch):
    with session_factory() as session:
        _completed_task(session)
        original_result = session.get(Task, "drive-task").result

    calls = {"model": 0, "drive": 0}

    class FailingStore:
        def save_result(self, task_id, prompt, result):
            calls["drive"] += 1
            raise RuntimeError("Drive API unreachable")

    monkeypatch.setattr(task_service, "_drive_store", lambda: FailingStore())

    task_service.save_pending_drive_output("drive-task", session_factory)
    with session_factory() as session:
        task = session.get(Task, "drive-task")
        assert task.status == "completed"
        assert task.result == original_result
        assert task.drive_status == "pending"
        assert task.drive_attempt_count == 1
        assert task.drive_error is not None
        assert task.drive_next_attempt_at > 0

    class WorkingStore:
        def save_result(self, task_id, prompt, result):
            calls["drive"] += 1
            return {"id": "file-1", "name": f"task-{task_id}-result.md", "webViewLink": "https://drive.example/x"}

    monkeypatch.setattr(task_service, "_drive_store", lambda: WorkingStore())
    with session_factory() as session:
        task = session.get(Task, "drive-task")
        task.drive_next_attempt_at = 0.0
        session.commit()
    task_service.save_pending_drive_output("drive-task", session_factory)

    with session_factory() as session:
        task = session.get(Task, "drive-task")
        assert task.drive_status == "saved"
        assert task.drive_file_id == "file-1"
        assert task.drive_link == "https://drive.example/x"
        assert task.result == original_result
        assert calls["drive"] == 2
        assert calls["model"] == 0


def test_drive_upload_skipped_until_due(session_factory, monkeypatch):
    with session_factory() as session:
        task = _completed_task(session)
        task.drive_next_attempt_at = task_service.now() + 9999
        session.commit()

    called = []

    class Store:
        def save_result(self, task_id, prompt, result):
            called.append(task_id)
            return {"id": "f", "name": "n", "webViewLink": "w"}

    monkeypatch.setattr(task_service, "_drive_store", lambda: Store())
    task_service.save_pending_drive_output("drive-task", session_factory)
    assert called == []
    task_service.process_pending_drive_uploads(session_factory)
    assert called == []
