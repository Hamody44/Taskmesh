"""Retry feedback visibility: every failed sandbox attempt stays serialized
on the task (redacted) so the chat UI can show what went wrong per attempt."""
from __future__ import annotations

from app import tasks as task_service
from app.models import SandboxJob, Task


def _add_sandbox_task(session_factory, task_id: str) -> None:
    with session_factory() as session:
        session.add(Task(id=task_id, prompt="مهمة سكربت", status="sandbox_wait",
                         recommended_executor="gemini", created_at=1.0, max_attempts=3,
                         drive_artifacts=[], sandbox=True, result="print('مرحبا')"))
        session.commit()


def _running_job(session_factory, task_id: str, job_id: str, created_at: float) -> None:
    with session_factory() as session:
        job = task_service.create_sandbox_job(session, task_id, "print('x')")
        job.id = job_id
        job.status = "running"
        job.attempt_count = 1
        job.created_at = created_at
        session.commit()


def test_failed_attempt_is_preserved_and_serialized(session_factory):
    _add_sandbox_task(session_factory, "att-1")
    _running_job(session_factory, "att-1", "att-1-job", 1.0)
    with session_factory() as session:
        session.get(Task, "att-1").attempt_count = 1
        session.commit()
        task_service.fail_sandbox_job(
            session, "att-1-job", "exit code 1: FileNotFoundError: x", "w1")
        session.commit()
    with session_factory() as session:
        attempts = task_service.serialize_task(session, session.get(Task, "att-1"))["sandbox_attempts"]
    assert len(attempts) == 1
    first = attempts[0]
    assert first["status"] == "failed"
    assert "FileNotFoundError: x" in first["error"]
    assert first["script_tail"] == "print('x')"


def test_attempts_are_ordered_oldest_first(session_factory):
    _add_sandbox_task(session_factory, "att-2")
    _running_job(session_factory, "att-2", "att-2-job-1", 1.0)
    _running_job(session_factory, "att-2", "att-2-job-2", 2.0)
    with session_factory() as session:
        attempts = task_service.serialize_task(session, session.get(Task, "att-2"))["sandbox_attempts"]
    assert [a["id"] for a in attempts] == ["att-2-job-1", "att-2-job-2"]


def test_attempt_errors_are_redacted(session_factory, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    _add_sandbox_task(session_factory, "att-3")
    _running_job(session_factory, "att-3", "att-3-job", 1.0)
    with session_factory() as session:
        session.get(Task, "att-3").attempt_count = 1
        session.commit()
        task_service.fail_sandbox_job(
            session, "att-3-job", "exit code 1: leak test-gemini-key", "w1")
        session.commit()
    with session_factory() as session:
        attempts = task_service.serialize_task(session, session.get(Task, "att-3"))["sandbox_attempts"]
    assert all("test-gemini-key" not in (a["error"] or "") for a in attempts)


def test_non_sandbox_task_has_no_attempts(session_factory):
    with session_factory() as session:
        session.add(Task(id="att-4", prompt="مهمة عادية", status="completed",
                         created_at=1.0, max_attempts=3, drive_artifacts=[]))
        session.commit()
    with session_factory() as session:
        task = session.get(Task, "att-4")
        assert task_service.serialize_task(session, task)["sandbox_attempts"] == []
