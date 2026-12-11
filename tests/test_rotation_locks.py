"""Executor pool tests: busy locks, rotation, and no concurrent reuse."""
from __future__ import annotations

import threading

from app import tasks as task_service
from app.models import ExecutorLease, Task


def _make_task(session, prompt: str) -> Task:
    task = Task(id=f"id-{prompt}", prompt=prompt, status="queued", created_at=1.0,
                max_attempts=3, drive_artifacts=[])
    session.add(task)
    session.commit()
    return task


def test_same_executor_not_reserved_for_two_tasks(session):
    first = _make_task(session, "task one")
    second = _make_task(session, "task two")

    first_executor = task_service.reserve_executor(session, first.id, "gemini")
    second_executor = task_service.reserve_executor(session, second.id, "gemini")

    assert first_executor == "gemini"
    assert second_executor == "cloudflare"
    leases = session.query(ExecutorLease).all()
    assert {lease.executor for lease in leases} == {"gemini", "cloudflare"}


def test_reserve_returns_none_when_all_executors_busy(session):
    first = _make_task(session, "one")
    second = _make_task(session, "two")
    third = _make_task(session, "three")

    task_service.reserve_executor(session, first.id, None)
    task_service.reserve_executor(session, second.id, None)
    assert task_service.reserve_executor(session, third.id, None) is None
    session.refresh(third)
    assert third.status == "queued"


def test_busy_lock_released_on_completion(session):
    task = _make_task(session, "one")
    executor = task_service.reserve_executor(session, task.id, "gemini")
    task_service.finish_task(session, task.id, executor, "done", None)
    assert session.query(ExecutorLease).count() == 0


def test_no_consecutive_same_executor(session):
    first = _make_task(session, "one")
    second = _make_task(session, "two")

    executor_one = task_service.reserve_executor(session, first.id, "gemini")
    task_service.finish_task(session, first.id, executor_one, "ok", None)
    executor_two = task_service.reserve_executor(session, second.id, "gemini")
    assert executor_two != executor_one


def test_recommendation_used_when_eligible(session):
    task = _make_task(session, "one")
    assert task_service.reserve_executor(session, task.id, "cloudflare") == "cloudflare"


def test_concurrent_reservations_never_share_executor(session_factory):
    """Threads reserving simultaneously must each get a distinct executor."""
    with session_factory() as session:
        ids = []
        for index in range(6):
            task = Task(id=f"conc-{index}", prompt=f"task {index}", status="queued",
                        created_at=float(index), max_attempts=3, drive_artifacts=[])
            session.add(task)
            session.commit()
            ids.append(task.id)

    results: list[str | None] = []
    results_lock = threading.Lock()

    def reserve(task_id: str) -> None:
        with session_factory() as session:
            executor = task_service.reserve_executor(session, task_id, None)
            session.commit()
            with results_lock:
                results.append(executor)

    threads = [threading.Thread(target=reserve, args=(task_id,)) for task_id in ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results.count(None) <= 2
    reserved = [r for r in results if r is not None]
    assert len(reserved) == len(set(reserved))
    assert set(reserved) <= {"gemini", "cloudflare"}
