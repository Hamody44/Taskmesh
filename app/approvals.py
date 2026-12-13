"""One-shot approvals for sensitive operations.

An approval is created server-side, displayed in the chat, and consumed
exactly once by a specific task. Expired, rejected, cancelled, or already
consumed approvals can never start execution.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from .models import Approval
from .tasks import now

DEFAULT_TTL_SECONDS = 3600

STATUS_LABELS = {
    "pending": "بانتظار الموافقة", "approved": "تمت الموافقة",
    "rejected": "مرفوضة", "expired": "منتهية", "cancelled": "ملغاة",
    "consumed": "مستخدمة",
}

OPERATION_LABELS = {
    "modify_files": "تعديل الملفات", "delete_files": "حذف ملفات",
    "overwrite_files": "استبدال ملفات", "run_sandbox": "تشغيل Sandbox",
    "run_blender": "تشغيل Blender", "run_godot": "تشغيل Godot",
    "install_packages": "تثبيت حزم", "run_tests": "تشغيل الاختبارات",
    "push_branch": "دفع تغييرات إلى فرع", "create_pr": "إنشاء Pull Request",
    "update_memory": "تحديث ذاكرة المشروع", "tool_config": "تغيير إعدادات الأدوات",
    "resume_execution": "استئناف تنفيذ متوقف", "apply_diff": "تطبيق تغييرات",
}

# Operations that never need approval.
_SAFE_OPERATIONS = {"explain", "show_plan", "show_diff", "read_context", "health"}


def approval_required(operation: str) -> bool:
    return operation not in _SAFE_OPERATIONS


def create_approval(session: Session, *, operation: str, summary: str = "",
                    details: list[str] | None = None,
                    conversation_id: str | None = None,
                    message_id: str | None = None,
                    plan_id: str | None = None, task_id: str | None = None,
                    risk: str = "medium",
                    ttl_seconds: int = DEFAULT_TTL_SECONDS) -> Approval:
    approval = Approval(
        id=str(uuid.uuid4()),
        conversation_id=conversation_id, message_id=message_id,
        plan_id=plan_id, task_id=task_id,
        operation=operation[:40],
        summary=(summary or OPERATION_LABELS.get(operation, operation))[:255],
        details=[str(item)[:255] for item in (details or [])][:20],
        risk=risk, status="pending", created_at=now(),
        expires_at=now() + max(60, ttl_seconds),
    )
    session.add(approval)
    session.flush()
    return approval


def get_approval(session: Session, approval_id: str) -> Approval | None:
    return session.get(Approval, approval_id)


def _expired(approval: Approval) -> bool:
    return approval.expires_at is not None and approval.expires_at < now()


def approve(session: Session, approval_id: str) -> Approval | None:
    approval = session.get(Approval, approval_id)
    if approval is None:
        return None
    if approval.status == "pending" and _expired(approval):
        approval.status = "expired"
        session.flush()
    if approval.status == "pending":
        approval.status = "approved"
        session.flush()
    return approval


def reject(session: Session, approval_id: str) -> Approval | None:
    approval = session.get(Approval, approval_id)
    if approval is None:
        return None
    if approval.status in ("pending", "approved"):
        approval.status = "rejected"
        session.flush()
    return approval


def cancel(session: Session, approval_id: str) -> Approval | None:
    approval = session.get(Approval, approval_id)
    if approval is None:
        return None
    if approval.status in ("pending", "approved"):
        approval.status = "cancelled"
        session.flush()
    return approval


def consume(session: Session, approval_id: str, *, task_id: str) -> Approval | None:
    """Atomically spend an approved, unexpired approval on one task. Returns
    None when the approval cannot be used (missing, wrong task, expired,
    rejected, or already consumed) — callers must not execute in that case."""
    approval = session.get(Approval, approval_id)
    if approval is None:
        return None
    if approval.status == "pending" and _expired(approval):
        approval.status = "expired"
        session.flush()
        return None
    if approval.status != "approved":
        return None
    if approval.task_id and approval.task_id != task_id:
        return None
    approval.status = "consumed"
    approval.consumed_at = now()
    if not approval.task_id:
        approval.task_id = task_id
    session.flush()
    return approval


def serialize(approval: Approval) -> dict[str, Any]:
    return {
        "id": approval.id,
        "conversation_id": approval.conversation_id,
        "message_id": approval.message_id,
        "plan_id": approval.plan_id,
        "task_id": approval.task_id,
        "operation": approval.operation,
        "operation_label": OPERATION_LABELS.get(
            approval.operation.split(":", 1)[0], approval.operation),
        "summary": approval.summary,
        "details": list(approval.details or []),
        "risk": approval.risk,
        "status": approval.status,
        "status_label": STATUS_LABELS.get(approval.status, approval.status),
        "created_at": approval.created_at,
        "expires_at": approval.expires_at,
    }
