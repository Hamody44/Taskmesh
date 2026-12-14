"""Database models for tasks, executor leases, and internal state."""
from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import Boolean, Float, Index, Integer, JSON, LargeBinary, String, Text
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

    # Chat threads: the conversation this task belongs to (NULL for Discord
    # submissions and legacy standalone tasks).
    conversation_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)

    # Sandbox tasks: the model produces a script that a remote sandbox
    # worker executes; execution output is appended to the result.
    sandbox: Mapped[bool] = mapped_column(Boolean, default=False)

    # Per-message execution controls chosen in the chat composer.
    requested_provider: Mapped[Optional[str]] = mapped_column(String(20))
    execution_mode: Mapped[Optional[str]] = mapped_column(String(20))

    # Approved plan driving this task (complex requests only).
    plan_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)

    # Recovery: classification of an interrupted execution plus the
    # idempotency key of the last resume/restart request.
    recovery_state: Mapped[Optional[str]] = mapped_column(String(24))
    recovery_request_id: Mapped[Optional[str]] = mapped_column(String(80))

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


class Conversation(Base):
    """A chat thread: an ordered stream of user messages, each one spawning
    an execution (Task) whose result is shown as the assistant's reply."""

    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[float] = mapped_column(Float, index=True)
    updated_at: Mapped[Optional[float]] = mapped_column(Float, index=True)


class Message(Base):
    """One user message inside a conversation; `task_id` links the execution
    it spawned. Assistant replies are derived from the linked task's live
    state, so results appear without any write-back."""

    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(12), default="user")
    text: Mapped[str] = mapped_column(Text)
    task_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    created_at: Mapped[float] = mapped_column(Float, index=True)
    # Client-generated idempotency key: a retried submission with the same
    # key returns the original message instead of spawning a duplicate task.
    request_id: Mapped[Optional[str]] = mapped_column(String(80), index=True)

    __table_args__ = (
        Index("ux_messages_conversation_request", "conversation_id", "request_id", unique=True),
    )


class SandboxJob(Base):
    """One script execution handed to a remote sandbox worker.

    The script is produced by a completed sandbox task's model call; the
    remote worker claims queued jobs, runs the script with no access to any
    credential, and reports the outcome back through token-authenticated
    endpoints. Expired leases are re-queued by the local worker.
    """

    __tablename__ = "sandbox_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    script: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    output: Mapped[Optional[str]] = mapped_column(Text)
    # Live tail streamed by the bridge while the script runs (cleared on claim).
    partial_output: Mapped[Optional[str]] = mapped_column(Text)
    # Sequence number of the last accepted progress report (dedup).
    progress_seq: Mapped[Optional[int]] = mapped_column(Integer)
    error: Mapped[Optional[str]] = mapped_column(Text)
    exit_code: Mapped[Optional[int]] = mapped_column(Integer)
    worker_id: Mapped[Optional[str]] = mapped_column(String(255))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    next_attempt_at: Mapped[Optional[float]] = mapped_column(Float)
    lease_until: Mapped[Optional[float]] = mapped_column(Float)
    created_at: Mapped[float] = mapped_column(Float, index=True)
    updated_at: Mapped[Optional[float]] = mapped_column(Float)
    completed_at: Mapped[Optional[float]] = mapped_column(Float)

    # Media processing: input artifact ids shipped to the worker on claim.
    media_artifact_ids: Mapped[list[str]] = mapped_column(JSON, default=list)


class SandboxFile(Base):
    """A non-text output file produced by a sandbox execution (script,
    image, archive…), stored in the database so the chat can offer a
    download without exposing any sandbox filesystem path."""

    __tablename__ = "sandbox_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    message_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    size: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(100), default="application/octet-stream")
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[float] = mapped_column(Float, index=True)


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


class ProjectMemory(Base):
    """A stable project instruction the owner saved (or confirmed).

    Injected into model prompts as bounded context only — never as
    executable instructions. Secret-like values are rejected at write time.
    """

    __tablename__ = "project_memory"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(36), default="default", index=True)
    key: Mapped[str] = mapped_column(String(255))
    value: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(30), default="project")
    source: Mapped[str] = mapped_column(String(30), default="user")
    confidence: Mapped[str] = mapped_column(String(20), default="confirmed")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[float] = mapped_column(Float, index=True)
    updated_at: Mapped[Optional[float]] = mapped_column(Float)


class Plan(Base):
    """A structured plan for a complex request, approved before execution.

    `steps` is a JSON list of {id, title, description, kind,
    requires_approval}. Approval is tied to `version`; editing the plan
    bumps the version and invalidates earlier approvals.
    """

    __tablename__ = "plans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    message_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    task_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    intent: Mapped[str] = mapped_column(String(40), default="ambiguous")
    requires_sandbox: Mapped[bool] = mapped_column(Boolean, default=False)
    title: Mapped[str] = mapped_column(String(255), default="")
    explanation: Mapped[str] = mapped_column(Text, default="")
    risk: Mapped[str] = mapped_column(String(10), default="medium")
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="awaiting_approval", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    approved_version: Mapped[Optional[int]] = mapped_column(Integer)
    approvals_created: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[float] = mapped_column(Float, index=True)
    updated_at: Mapped[Optional[float]] = mapped_column(Float)
    completed_at: Mapped[Optional[float]] = mapped_column(Float)


class Approval(Base):
    """One-shot consent for a sensitive operation.

    Consumed exactly once by a specific task/plan; expired or consumed
    approvals can never start execution.
    """

    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    message_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    plan_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    task_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    operation: Mapped[str] = mapped_column(String(40))
    summary: Mapped[str] = mapped_column(String(255), default="")
    details: Mapped[list[str]] = mapped_column(JSON, default=list)
    risk: Mapped[str] = mapped_column(String(10), default="medium")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    created_at: Mapped[float] = mapped_column(Float, index=True)
    expires_at: Mapped[Optional[float]] = mapped_column(Float)
    consumed_at: Mapped[Optional[float]] = mapped_column(Float)


class ChangeDiff(Base):
    """Before/after review record for a file-changing operation.

    `files` is a JSON list of per-file entries (path, operation, hashes,
    sizes, binary flag, unified diff). Generated diffs never apply
    themselves; review happens through the API.
    """

    __tablename__ = "change_diffs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    conversation_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    message_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    base_ref: Mapped[Optional[str]] = mapped_column(String(255))
    result_ref: Mapped[Optional[str]] = mapped_column(String(255))
    files: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="awaiting_review", index=True)
    created_at: Mapped[float] = mapped_column(Float, index=True)
    updated_at: Mapped[Optional[float]] = mapped_column(Float)


class AppState(Base):
    __tablename__ = "app_state"

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False, default="")


class MediaJob(Base):
    """Asynchronous media generation job (image/video via a Media Provider).

    Independent from SandboxJob: media generation never touches the sandbox.
    Stores artifact references and metadata only — never binary media data.
    `idempotency_key` is unique so double-clicks, HTTP retries, worker
    retries, and reconnects cannot create duplicate provider jobs.
    """

    __tablename__ = "media_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    message_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    task_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)

    media_type: Mapped[str] = mapped_column(String(12))
    operation: Mapped[str] = mapped_column(String(24))
    provider: Mapped[Optional[str]] = mapped_column(String(64))
    model: Mapped[Optional[str]] = mapped_column(String(255))
    provider_job_id: Mapped[Optional[str]] = mapped_column(String(512), index=True)
    status: Mapped[str] = mapped_column(String(20), default="created", index=True)
    prompt: Mapped[str] = mapped_column(Text)

    input_artifact_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    output_artifact_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)

    aspect_ratio: Mapped[Optional[str]] = mapped_column(String(12))
    width: Mapped[Optional[int]] = mapped_column(Integer)
    height: Mapped[Optional[int]] = mapped_column(Integer)
    duration_seconds: Mapped[Optional[float]] = mapped_column(Float)
    output_format: Mapped[Optional[str]] = mapped_column(String(12))
    progress: Mapped[Optional[float]] = mapped_column(Float)

    idempotency_key: Mapped[Optional[str]] = mapped_column(String(80))
    attempt_number: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[Optional[str]] = mapped_column(String(64))
    error_message: Mapped[Optional[str]] = mapped_column(Text)

    created_at: Mapped[float] = mapped_column(Float, index=True)
    submitted_at: Mapped[Optional[float]] = mapped_column(Float)
    completed_at: Mapped[Optional[float]] = mapped_column(Float)
    cancelled_at: Mapped[Optional[float]] = mapped_column(Float)
    last_polled_at: Mapped[Optional[float]] = mapped_column(Float)

    __table_args__ = (
        Index("ux_media_jobs_idempotency", "idempotency_key", unique=True),
    )


class MediaArtifact(Base):
    """A media result file (image/video) stored on disk under a controlled
    name, with its hash and metadata in the database. Binary data itself is
    never stored in the database; `storage_path` is server-side only and is
    never exposed through the API."""

    __tablename__ = "media_artifacts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    message_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    media_job_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)

    filename: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_path: Mapped[str] = mapped_column(String(512))

    media_type: Mapped[str] = mapped_column(String(12))
    width: Mapped[Optional[int]] = mapped_column(Integer)
    height: Mapped[Optional[int]] = mapped_column(Integer)
    duration_seconds: Mapped[Optional[float]] = mapped_column(Float)

    provider: Mapped[Optional[str]] = mapped_column(String(64))
    provider_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[float] = mapped_column(Float, index=True)
