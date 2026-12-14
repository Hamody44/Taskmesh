"""Worker cycle tests with fully mocked executors and Drive."""
from __future__ import annotations

import threading

import pytest

from app import worker
from app.http_client import ProviderError
from app.models import Task


class FakeDriveStore:
    def __init__(self):
        self.calls = []

    def save_result(self, task_id, prompt, result):
        self.calls.append((task_id, prompt, result))
        return {"id": f"drive-{task_id}", "name": f"task-{task_id}-result.md",
                "webViewLink": f"https://drive.example/{task_id}"}


@pytest.fixture()
def fake_drive(monkeypatch):
    store = FakeDriveStore()
    monkeypatch.setattr("app.tasks._drive_store", lambda: store)
    return store


def test_worker_completes_queued_task(session_factory, fake_drive, monkeypatch):
    executed = {}

    def fake_gemini(prompt, model=None):
        executed["gemini"] = prompt
        return "تم التنفيذ بواسطة Gemini"

    monkeypatch.setitem(worker.EXECUTE, "gemini", fake_gemini)
    for other in ("cloudflare", "openrouter"):
        monkeypatch.setitem(
            worker.EXECUTE, other,
            lambda prompt, model=None: (_ for _ in ()).throw(AssertionError("must not run")),
        )

    with session_factory() as session:
        session.add(Task(id="w-1", prompt="مهمة الاختبار", status="queued",
                         recommended_executor="gemini", created_at=1.0, max_attempts=3,
                         drive_artifacts=[]))
        session.commit()

    active: dict[str, threading.Thread] = {}
    started = worker.run_dispatch_cycle(session_factory, active, threading.Lock())
    assert started == 1
    for thread in list(active.values()):
        thread.join(timeout=10)

    with session_factory() as session:
        task = session.get(Task, "w-1")
        assert task.status == "completed"
        assert task.result == "تم التنفيذ بواسطة Gemini"
        assert task.executor == "gemini"
        assert executed["gemini"] == "مهمة الاختبار"
        assert fake_drive.calls == [("w-1", "مهمة الاختبار", "تم التنفيذ بواسطة Gemini")]
        assert task.drive_status == "saved"
        assert task.drive_link == "https://drive.example/w-1"


def test_worker_retries_transient_error_then_succeeds(session_factory, fake_drive, monkeypatch):
    attempts: list[str] = []

    def flaky_gemini(prompt, model=None):
        attempts.append("gemini")
        if attempts.count("gemini") == 1:
            raise ProviderError("HTTP 503 from provider", retryable=True)
        return "نجحت بعد إعادة المحاولة"

    def flaky_cloudflare(prompt, model=None):
        attempts.append("cloudflare")
        if attempts.count("cloudflare") == 1:
            raise ProviderError("HTTP 503 from provider", retryable=True)
        return "نجحت بعد إعادة المحاولة"

    def flaky_openrouter(prompt, model=None):
        attempts.append("openrouter")
        if attempts.count("openrouter") == 1:
            raise ProviderError("HTTP 503 from provider", retryable=True)
        return "نجحت بعد إعادة المحاولة"

    monkeypatch.setitem(worker.EXECUTE, "gemini", flaky_gemini)
    monkeypatch.setitem(worker.EXECUTE, "cloudflare", flaky_cloudflare)
    monkeypatch.setitem(worker.EXECUTE, "openrouter", flaky_openrouter)

    with session_factory() as session:
        session.add(Task(id="w-2", prompt="مهمة متقطعة", status="queued",
                         recommended_executor="gemini", created_at=1.0, max_attempts=3,
                         drive_artifacts=[]))
        session.commit()

    active: dict[str, threading.Thread] = {}
    worker.run_dispatch_cycle(session_factory, active, threading.Lock())
    for thread in list(active.values()):
        thread.join(timeout=10)
    with session_factory() as session:
        task = session.get(Task, "w-2")
        assert task.status == "retry_wait"
        assert task.attempt_count == 1

    # Make the retry due. Rotation may alternate executors, so keep cycling
    # until the task completes within its attempt budget.
    for _ in range(5):
        with session_factory() as session:
            task = session.get(Task, "w-2")
            if task.status == "completed":
                break
            task.next_attempt_at = 0.0
            session.commit()
        active = {}
        worker.run_dispatch_cycle(session_factory, active, threading.Lock())
        for thread in list(active.values()):
            thread.join(timeout=10)

    with session_factory() as session:
        task = session.get(Task, "w-2")
        assert task.status == "completed"
        assert 2 <= task.attempt_count <= task.max_attempts
        assert task.result == "نجحت بعد إعادة المحاولة"
        assert task.drive_status == "saved"


def test_worker_passes_recommended_model_to_executor(session_factory, fake_drive, monkeypatch):
    seen: dict[str, str | None] = {}

    def fake_openrouter(prompt, model=None):
        seen["model"] = model
        return "تم بواسطة OpenRouter"

    monkeypatch.setitem(worker.EXECUTE, "openrouter", fake_openrouter)
    for other in ("gemini", "cloudflare"):
        monkeypatch.setitem(
            worker.EXECUTE, other,
            lambda prompt, model=None: (_ for _ in ()).throw(AssertionError("must not run")),
        )

    with session_factory() as session:
        session.add(Task(id="w-4", prompt="مهمة", status="queued",
                         recommended_executor="openrouter",
                         recommended_model="nvidia/nemotron-3.5-lightning:free",
                         created_at=1.0, max_attempts=3, drive_artifacts=[]))
        session.commit()

    active: dict[str, threading.Thread] = {}
    worker.run_dispatch_cycle(session_factory, active, threading.Lock())
    for thread in list(active.values()):
        thread.join(timeout=10)

    assert seen["model"] == "nvidia/nemotron-3.5-lightning:free"
    with session_factory() as session:
        task = session.get(Task, "w-4")
        assert task.status == "completed"
        assert task.executor == "openrouter"


def test_worker_never_duplicates_execution_across_cycles(session_factory, fake_drive, monkeypatch):
    """A running task with an active lease is not picked up again."""
    calls = []

    def slow(prompt, model=None):
        calls.append(prompt)

    monkeypatch.setitem(worker.EXECUTE, "gemini", slow)
    monkeypatch.setitem(worker.EXECUTE, "cloudflare", lambda prompt, model=None: calls.append("cf"))

    with session_factory() as session:
        session.add(Task(id="w-3", prompt="مهمة", status="queued", recommended_executor="gemini",
                         created_at=1.0, max_attempts=3, drive_artifacts=[]))
        session.commit()

    active: dict[str, threading.Thread] = {}
    lock = threading.Lock()
    worker.run_dispatch_cycle(session_factory, active, lock)
    assert "w-3" in active
    started = len(calls)
    worker.run_dispatch_cycle(session_factory, active, lock)
    assert len(calls) == started
    for thread in list(active.values()):
        thread.join(timeout=10)


def test_worker_uses_reserved_executors_model_on_failover(session_factory, fake_drive, monkeypatch):
    """A task recommended for one executor that fails over to another must
    never pass the first executor's model to the second one."""

    from app.models import ExecutorLease
    from app.tasks import now as task_now

    seen: dict[str, str | None] = {}

    def fake_gemini(prompt, model=None):
        seen["model"] = model
        return "تم بواسطة Gemini"

    monkeypatch.setitem(worker.EXECUTE, "gemini", fake_gemini)
    for other in ("cloudflare", "openrouter"):
        monkeypatch.setitem(
            worker.EXECUTE, other,
            lambda prompt, model=None: (_ for _ in ()).throw(AssertionError("must not run")),
        )

    with session_factory() as session:
        session.add(ExecutorLease(executor="openrouter", task_id="other-task",
                                  lease_until=task_now() + 999))
        session.add(Task(id="w-5", prompt="مهمة", status="queued",
                         recommended_executor="openrouter",
                         recommended_model="nvidia/nemotron-3.5-lightning:free",
                         created_at=1.0, max_attempts=3, drive_artifacts=[]))
        session.commit()

    active: dict[str, threading.Thread] = {}
    worker.run_dispatch_cycle(session_factory, active, threading.Lock())
    for thread in list(active.values()):
        thread.join(timeout=10)

    assert seen["model"] is not None
    assert "llama-3.3" not in str(seen["model"])
    with session_factory() as session:
        task = session.get(Task, "w-5")
        assert task.status == "completed"
        assert task.executor == "gemini"


def test_worker_bootstraps_media_providers(monkeypatch, tmp_path):
    from app.media.providers import registry

    monkeypatch.setenv("MEDIA_STORAGE_DIR", str(tmp_path / "media"))
    monkeypatch.setenv("MEDIA_ENABLE_GEMINI", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    registry.clear_registry()
    try:
        registered = worker.bootstrap_worker()
    finally:
        registry.clear_registry()
    assert "gemini" in registered
