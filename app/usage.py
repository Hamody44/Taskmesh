"""Usage statistics for the private owner's monitoring view.

Aggregates are read-only counts and durations computed from the task,
conversation, sandbox-job, and sandbox-file tables. No prompt text, results,
errors, credentials, or any other content is ever included — the monitoring
view is numbers only.
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Conversation, Message, SandboxFile, SandboxJob, Task
from .tasks import now

_DURATION_SAMPLE_LIMIT = 500


def _counts(session: Session, column, *filters) -> dict[str, int]:
    query = select(column, func.count()).group_by(column)
    for condition in filters:
        query = query.where(condition)
    return {status or "unknown": count for status, count in session.execute(query)}


def _durations(session: Session) -> list[float]:
    rows = session.execute(
        select(Task.created_at, Task.completed_at)
        .where(
            Task.status == "completed",
            Task.completed_at.is_not(None),
        )
        .order_by(Task.completed_at.desc())
        .limit(_DURATION_SAMPLE_LIMIT)
    ).all()
    return [max(0.0, completed - created) for created, completed in rows]


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1))))
    return round(ordered[index], 1)


def usage_summary(session: Session) -> dict:
    current = now()
    day_ago = current - 86_400.0

    by_status = _counts(session, Task.status)
    last_24h_by_status = _counts(session, Task.status, Task.created_at >= day_ago)

    executors: dict[str, dict[str, int]] = {}
    for executor, status, count in session.execute(
        select(Task.executor, Task.status, func.count())
        .where(Task.executor.is_not(None))
        .group_by(Task.executor, Task.status)
    ):
        bucket = executors.setdefault(executor, {"total": 0})
        key = {"completed": "completed", "failed": "failed"}.get(status, "other")
        bucket[key] = bucket.get(key, 0) + count
        bucket["total"] += count

    durations = _durations(session)
    duration_stats = {
        "completed_count": len(durations),
        "avg_seconds": round(sum(durations) / len(durations), 1) if durations else None,
        "p95_seconds": _percentile(durations, 0.95),
    }

    sandbox_by_status = _counts(session, SandboxJob.status)
    sandbox_durations = [
        max(0.0, (completed or current) - created)
        for created, completed in session.execute(
            select(SandboxJob.created_at, SandboxJob.completed_at)
            .where(SandboxJob.status == "completed")
            .order_by(SandboxJob.completed_at.desc())
            .limit(_DURATION_SAMPLE_LIMIT)
        )
    ]

    return {
        "generated_at": current,
        "tasks": {
            "total": sum(by_status.values()),
            "by_status": by_status,
            "last_24h_total": sum(last_24h_by_status.values()),
            "last_24h_by_status": last_24h_by_status,
        },
        "executors": executors,
        "duration": duration_stats,
        "sandbox": {
            "jobs_total": sum(sandbox_by_status.values()),
            "jobs_by_status": sandbox_by_status,
            "avg_seconds": (
                round(sum(sandbox_durations) / len(sandbox_durations), 1)
                if sandbox_durations else None
            ),
            "files": session.scalar(select(func.count()).select_from(SandboxFile)) or 0,
        },
        "conversations": {
            "total": session.scalar(select(func.count()).select_from(Conversation)) or 0,
            "messages": session.scalar(select(func.count()).select_from(Message)) or 0,
        },
    }
