"""Database models for tasks, executor leases, and internal state."""
from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import Float, Integer, JSON, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    prompt: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    executor: Mapped[Optional[str]] = mapped_column(String(20))
    recommended_executor: Mapped[Optional[str]] = mapped_column(String(20))
    recommended_model: Mapped[Optional[str]] = mapped_column(String(255))
    result: Mapped[Optional[str]] = mapped_column(Text)
    error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[float] = mapped_column(Float, index=True)
    updated_at: Mapped[Optional[float]] = mapped_column(Float)
    started_at: Mapped[Optional[float]] = mapped_column(Float)
    completed_at: Mapped[Optional[float]] = mapped_column(Float)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    next_attempt_at: Mapped[Optional[float]] = mapped_column(Float)

    drive_file_id: Mapped[Optional[str]] = mapped_column(String(255))
    drive_link: Mapped[Optional[str]] = mapped_column(String(1024))
    drive_status: Mapped[str] = mapped_column(String(20), default="not_ready")
    drive_error: Mapped[Optional[str]] = mapped_column(Text)
    drive_attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    drive_next_attempt_at: Mapped[Optional[float]] = mapped_column(Float)
    drive_artifacts: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)

    # Discord user id that submitted the task (NULL for web submissions).
    discord_user_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)

    # Reply chains: a follow-up task points at the task it continues.
    parent_task_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)

    # GitHub connector: optional repo context (read) and result push (write).
    github_repo: Mapped[Optional[str]] = mapped_column(String(255))
    github_branch: Mapped[Optional[str]] = mapped_column(String(255))
    github_read_paths: Mapped[Optional[list[Any]]] = mapped_column(JSON, default=list)
    github_write_path: Mapped[Optional[str]] = mapped_column(String(512))
    github_status: Mapped[str] = mapped_column(String(20), default="not_ready")
    github_link: Mapped[Optional[str]] = mapped_column(String(1024))
    github_error: Mapped[Optional[str]] = mapped_column(Text)
    github_attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    github_next_attempt_at: Mapped[Optional[float]] = mapped_column(Float)


class ExecutorLease(Base):
    """Busy lock: one active task per executor at a time."""

    __tablename__ = "executor_leases"

    executor: Mapped[str] = mapped_column(String(20), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    lease_until: Mapped[float] = mapped_column(Float, nullable=False)


class ProviderCooldown(Base):
    """Temporary unavailability after a quota/rate-limit error.

    A provider in cooldown is skipped by the reservation logic until the
    cooldown expires, so quota errors are never retried aggressively.
    """

    __tablename__ = "provider_cooldowns"

    executor: Mapped[str] = mapped_column(String(20), primary_key=True)
    until: Mapped[float] = mapped_column(Float, nullable=False)


class AppState(Base):
    __tablename__ = "app_state"

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False, default="")
