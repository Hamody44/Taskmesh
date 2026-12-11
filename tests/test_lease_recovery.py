"""Worker lease recovery: restarts must never duplicate execution."""
from __future__ import annotations

from app import tasks as task_service
from app.models import ExecutorLease, Task


def _running_task(session, task_id: str, attempt_count: int = 1) -> Task:
    task = Task(id=task_id, prompt="المهمة", status="running", executor="gemini",
                created_at=1.0, attempt_count=attempt_count, max_attempts=3,
                drive_artifacts=[])
    session.add(task)
    session.commit()
    return task


def test_expired_lease_returns_task_to_retry_wait(session):
    _running_task(session, "lease-1")
    session.add(ExecutorLease(executor="gemini", task_id="lease-1", lease_until=-1.0))
    session.commit()

    recovered = task_service.recover_expired_leases(session)
    session.commit()

    assert recovered == 1
    task = session.get(Task, "lease-1")
    assert task.status == "retry_wait"
    assert task.executor is None
    assert task.next_attempt_at is not None
    assert session.query(ExecutorLease).count() == 0


def test_expired_lease_fails_task_at_max_attempts(session):
    _running_task(session, "lease-2", attempt_count=3)
    session.add(ExecutorLease(executor="gemini", task_id="lease-2", lease_until=-1.0))
    session.commit()

    task_service.recover_expired_leases(session)
    session.commit()

    task = session.get(Task, "lease-2")
    assert task.status == "failed"
    assert "maximum attempts" in (task.error or "")


def test_active_leases_are_kept(session):
    _running_task(session, "lease-3")
    session.add(ExecutorLease(executor="gemini", task_id="lease-3", lease_until=task_service.now() + 999))
    session.commit()

    assert task_service.recover_expired_leases(session) == 0
    task = session.get(Task, "lease-3")
    assert task.status == "running"
    assert session.query(ExecutorLease).count() == 1


def test_recovered_task_is_reexecutable_after_recovery(session, monkeypatch):
    """A recovered task goes back to the queue and can be reserved again."""
    _running_task(session, "lease-4", attempt_count=1)
    session.add(ExecutorLease(executor="gemini", task_id="lease-4", lease_until=-1.0))
    session.commit()
    task_service.recover_expired_leases(session)
    session.commit()

    executor = task_service.reserve_executor(session, "lease-4", "gemini")
    assert executor is not None
    task = session.get(Task, "lease-4")
    assert task.status == "running"
    assert task.attempt_count == 2
