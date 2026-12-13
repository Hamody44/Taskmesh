"""Before/after diff records for file-changing operations.

Diffs are generated for review only — generating one never applies or
merges anything. Sandbox filesystem paths are never exposed; the record
keeps repository-relative paths only.
"""
from __future__ import annotations

import difflib
import hashlib
import uuid
from typing import Any

from sqlalchemy.orm import Session

from .models import ChangeDiff
from .tasks import now

MAX_INLINE_DIFF_BYTES = 64 * 1024
MAX_FILES = 50

EXCLUDED_NAMES = {".git", "node_modules", "__pycache__", ".venv", "venv",
                  "dist", "build", "coverage", ".cache"}
EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".log", ".tmp", ".swp", ".bak", "~")
EXCLUDED_PREFIXES = (".env", ".sandbox_script")


def excluded(path: str) -> bool:
    parts = [part for part in path.replace("\\", "/").split("/") if part]
    for part in parts:
        if part in EXCLUDED_NAMES or part.startswith(EXCLUDED_PREFIXES):
            return True
        if part.endswith(EXCLUDED_SUFFIXES):
            return True
    return False


def _is_binary(data: bytes | None) -> bool:
    if data is None:
        return False
    if b"\x00" in data[:8000]:
        return True
    lower = data[:512].lower()
    return any(marker in lower for marker in (b"blend", b"pk\x03\x04", b"\x89png"))


def _entry(path: str, before: bytes | None, after: bytes | None) -> dict[str, Any]:
    def digest(data: bytes | None) -> str | None:
        return hashlib.sha256(data).hexdigest() if data is not None else None

    before_size = len(before) if before is not None else 0
    after_size = len(after) if after is not None else 0
    binary = _is_binary(before) or _is_binary(after)
    if before is None:
        operation = "added"
    elif after is None:
        operation = "deleted"
    else:
        operation = "modified" if digest(before) != digest(after) else "unchanged"
    unified = ""
    too_large = max(before_size, after_size) > MAX_INLINE_DIFF_BYTES
    if not binary and not too_large and operation != "unchanged":
        before_text = (before or b"").decode("utf-8", errors="replace")
        after_text = (after or b"").decode("utf-8", errors="replace")
        unified = "".join(difflib.unified_diff(
            before_text.splitlines(keepends=True),
            after_text.splitlines(keepends=True),
            fromfile=f"a/{path}", tofile=f"b/{path}",
        ))[: MAX_INLINE_DIFF_BYTES * 2]
    _, _, suffix = path.rpartition(".")
    return {
        "path": path,
        "operation": operation,
        "before_hash": digest(before),
        "after_hash": digest(after),
        "before_size": before_size,
        "after_size": after_size,
        "binary": binary,
        "language": suffix[:20],
        "too_large": too_large,
        "unified_diff": unified,
    }


def create_diff(session: Session, *, task_id: str,
                conversation_id: str | None = None,
                message_id: str | None = None,
                files: list[dict[str, Any]],
                base_ref: str | None = None,
                result_ref: str | None = None) -> ChangeDiff:
    entries = [entry for entry in files if not excluded(entry["path"])][:MAX_FILES]
    record = ChangeDiff(
        id=str(uuid.uuid4()), task_id=task_id,
        conversation_id=conversation_id, message_id=message_id,
        base_ref=base_ref, result_ref=result_ref,
        files=entries, status="awaiting_review",
        created_at=now(), updated_at=now(),
    )
    session.add(record)
    session.flush()
    return record


def github_file_diff(session: Session, *, task, path: str,
                     before: bytes | None, after: bytes | None) -> ChangeDiff:
    """Record what a GitHub push changed: the connector reads the file's
    previous content before writing, so review data stays accurate."""
    return create_diff(
        session, task_id=task.id, conversation_id=task.conversation_id,
        files=[_entry(path, before, after)],
        base_ref=task.github_branch or None,
        result_ref=task.github_branch or None,
    )


def sandbox_files_diff(session: Session, *, task,
                       files: list[tuple[str, bytes]]) -> ChangeDiff:
    """Non-repository sandbox work: every uploaded output file is a new
    artifact, so the diff is a list of added files (metadata for binary
    or oversized ones)."""
    entries = [_entry(filename, None, data) for filename, data in files]
    return create_diff(session, task_id=task.id,
                       conversation_id=task.conversation_id, files=entries)


def review(session: Session, diff_id: str, action: str) -> ChangeDiff | None:
    """Transition a diff through review. apply/approve are idempotent;
    a discarded diff stays rejected."""
    record = session.get(ChangeDiff, diff_id)
    if record is None:
        return None
    transitions = {
        "approve": {"awaiting_review", "generated", "approved", "applied"},
        "apply": {"awaiting_review", "generated", "approved", "applied"},
        "reject": {"awaiting_review", "generated", "approved", "rejected"},
        "discard": set(),
    }
    allowed = transitions.get(action)
    if allowed is None or record.status not in allowed:
        return record
    record.status = {"approve": "approved", "apply": "applied",
                     "reject": "rejected", "discard": "rejected"}[action]
    record.updated_at = now()
    session.flush()
    return record


def delete_diff(session: Session, diff_id: str) -> bool:
    record = session.get(ChangeDiff, diff_id)
    if record is None:
        return False
    session.delete(record)
    session.flush()
    return True


def serialize(record: ChangeDiff) -> dict[str, Any]:
    return {
        "id": record.id,
        "task_id": record.task_id,
        "conversation_id": record.conversation_id,
        "message_id": record.message_id,
        "base_ref": record.base_ref,
        "result_ref": record.result_ref,
        "files": list(record.files or []),
        "status": record.status,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }
