"""Plans: a structured preview of a complex request, approved before run.

Plan generation is deterministic (intent → steps), so no model call is
needed to decide what will happen. Approval is tied to the plan version;
editing the plan bumps the version and invalidates prior approvals. All
approval transitions are idempotent.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .intent import classify_intent
from .models import Approval, Plan, Task
from .tasks import now

PLAN_INTENTS = {
    "execution", "runtime_validation", "artifact_generation",
    "file_creation", "file_modification",
    "repository_inspection", "repository_modification",
}

STATUS_LABELS = {
    "draft": "مسودة", "awaiting_approval": "في انتظار الموافقة",
    "approved": "تمت الموافقة", "rejected": "مرفوضة", "running": "جارٍ التنفيذ",
    "paused": "متوقفة مؤقتاً", "completed": "اكتملت", "failed": "فشلت",
    "cancelled": "أُلغيت",
}


def _step(sid: int, title: str, description: str, kind: str,
          requires_approval: bool = False) -> dict[str, Any]:
    return {
        "id": sid, "title": title, "description": description,
        "kind": kind, "requires_approval": requires_approval,
    }


def build_steps(intent: str, *, has_repo: bool, sandbox: bool) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    if intent == "repository_inspection" or (intent == "repository_modification"):
        steps.append(_step(1, "فحص المستودع المحدد",
                           "قراءة الملفات ذات الصلة وتحديد نقاط البداية",
                           "inspect"))
    if intent in ("file_modification", "repository_modification"):
        steps.append(_step(2, "تعديل الملفات المطلوبة",
                           "تطبيق التغييرات المطلوبة على الملفات",
                           "modify", requires_approval=True))
    if intent == "artifact_generation":
        steps.append(_step(1, "توليد الملف المطلوب",
                           "تشغيل السكربت المنتج للملف داخل بيئة التنفيذ",
                           "artifact", requires_approval=True))
    if intent == "file_creation":
        steps.append(_step(1, "إنشاء الملفات",
                           "كتابة الملفات الناتجة داخل بيئة التنفيذ",
                           "modify", requires_approval=True))
    if sandbox:
        steps.append(_step(len(steps) + 1, "تشغيل Sandbox",
                           "تنفيذ السكربت في بيئة معزولة ومتابعة المخرجات",
                           "sandbox", requires_approval=True))
    if intent == "runtime_validation":
        steps.append(_step(len(steps) + 1, "التحقق من النتيجة",
                           "تشغيل الفحوصات والتأكد من أن المخرجات صحيحة",
                           "validate", requires_approval=True))
    if has_repo and intent == "repository_modification":
        steps.append(_step(len(steps) + 1, "إنشاء Pull Request مسودة",
                           "دفع التغييرات إلى فرع عمل وفتح مسودة PR",
                           "github_pr", requires_approval=True))
    steps.append(_step(len(steps) + 1, "تلخيص النتيجة",
                       "عرض المخرجات والملفات الناتجة في المحادثة", "summarize"))
    return steps


def plan_risk(intent: str, has_repo: bool) -> str:
    if intent == "repository_modification" or (has_repo and intent in
                                               ("file_modification", "artifact_generation")):
        return "high"
    if intent in ("execution", "runtime_validation", "artifact_generation",
                  "file_creation", "file_modification"):
        return "medium"
    return "low"


def plan_title(intent: str) -> str:
    titles = {
        "execution": "تنفيذ طلب تشغيل",
        "runtime_validation": "تحقق داخل بيئة التنفيذ",
        "artifact_generation": "توليد ملف أو ناتج حقيقي",
        "file_creation": "إنشاء ملفات جديدة",
        "file_modification": "تعديل ملفات قائمة",
        "repository_inspection": "فحص مستودع GitHub",
        "repository_modification": "تعديل مستودع GitHub وفتح PR",
    }
    return titles.get(intent, "خطة تنفيذ")


def plan_required(intent: str) -> bool:
    return intent in PLAN_INTENTS


def create_plan(session: Session, *, conversation_id: str | None,
                message_id: str | None, task_id: str | None,
                intent: str, requires_sandbox: bool,
                has_repo: bool = False) -> Plan:
    plan = Plan(
        id=str(uuid.uuid4()),
        conversation_id=conversation_id, message_id=message_id, task_id=task_id,
        intent=intent, requires_sandbox=bool(requires_sandbox),
        title=plan_title(intent),
        explanation="راجع الخطوات قبل التنفيذ؛ لن يبدأ أي تنفيذ قبل موافقتك.",
        risk=plan_risk(intent, has_repo),
        steps=build_steps(intent, has_repo=has_repo, sandbox=bool(requires_sandbox)),
        status="awaiting_approval", version=1,
        created_at=now(), updated_at=now(),
    )
    session.add(plan)
    session.flush()
    return plan


def get_plan(session: Session, plan_id: str) -> Plan | None:
    return session.get(Plan, plan_id)


def plan_for_task(session: Session, task_id: str) -> Plan | None:
    return session.scalars(
        select(Plan).where(Plan.task_id == task_id).order_by(Plan.created_at.desc()).limit(1)
    ).first()


def execution_blocked(session: Session, task: Task) -> bool:
    """True while the task's plan still needs the owner's approval (or was
    rejected/cancelled). A task with no plan is never blocked."""
    if not task.plan_id:
        return False
    plan = session.get(Plan, task.plan_id)
    return plan is None or plan.status in ("draft", "awaiting_approval",
                                           "rejected", "cancelled")


def approve_plan(session: Session, plan_id: str) -> Plan | None:
    """Idempotent: approving twice keeps one execution; a plan whose version
    changed after display returns to awaiting_approval on its own."""
    plan = session.get(Plan, plan_id)
    if plan is None:
        return None
    if plan.status in ("approved", "running", "completed"):
        return plan
    if plan.status in ("rejected", "cancelled"):
        return plan
    if plan.status == "failed" and plan.approved_version == plan.version:
        return plan
    plan.status = "approved"
    plan.approved_version = plan.version
    plan.updated_at = now()
    session.flush()
    return plan


def reject_plan(session: Session, plan_id: str) -> Plan | None:
    plan = session.get(Plan, plan_id)
    if plan is None:
        return None
    if plan.status in ("rejected", "cancelled", "completed"):
        return plan
    plan.status = "rejected"
    plan.updated_at = now()
    session.flush()
    return plan


def cancel_plan(session: Session, plan_id: str) -> Plan | None:
    plan = session.get(Plan, plan_id)
    if plan is None:
        return None
    if plan.status in ("completed", "cancelled"):
        return plan
    plan.status = "cancelled"
    plan.updated_at = now()
    session.flush()
    return plan


def mark_plan_running(session: Session, plan_id: str) -> None:
    plan = session.get(Plan, plan_id)
    if plan is not None and plan.status == "approved":
        plan.status = "running"
        plan.updated_at = now()
        session.flush()


def mark_plan_terminal(session: Session, task_id: str, *,
                       completed: bool) -> None:
    plan = plan_for_task(session, task_id)
    if plan is not None and plan.status == "running":
        plan.status = "completed" if completed else "failed"
        plan.completed_at = now()
        plan.updated_at = now()
        session.flush()


def edit_plan(session: Session, plan_id: str, steps: list[dict[str, Any]],
              title: str | None = None) -> Plan | None:
    """Replace the steps: bumps the version so any earlier approval no
    longer counts and the plan returns to awaiting_approval."""
    plan = session.get(Plan, plan_id)
    if plan is None:
        return None
    if plan.status in ("completed", "cancelled"):
        return plan
    clean: list[dict[str, Any]] = []
    for index, step in enumerate(steps[:20], start=1):
        if not isinstance(step, dict):
            continue
        clean.append({
            "id": index,
            "title": str(step.get("title") or f"خطوة {index}")[:200],
            "description": str(step.get("description") or "")[:500],
            "kind": str(step.get("kind") or "generic")[:30],
            "requires_approval": bool(step.get("requires_approval", False)),
        })
    if not clean:
        raise ValueError("خطة بدون خطوات")
    plan.steps = clean
    if title:
        plan.title = title[:255]
    plan.version = (plan.version or 1) + 1
    plan.status = "awaiting_approval"
    plan.approved_version = None
    plan.updated_at = now()
    session.flush()
    return plan


def create_step_approvals(session: Session, plan: Plan, *,
                          task_id: str | None = None,
                          conversation_id: str | None = None) -> list[Approval]:
    """Audit trail: one approved approval record per sensitive step, tied to
    this plan version so nothing else can reuse them."""
    created: list[Approval] = []
    for step in plan.steps or []:
        if not step.get("requires_approval"):
            continue
        approval = Approval(
            id=str(uuid.uuid4()),
            conversation_id=conversation_id or plan.conversation_id,
            message_id=plan.message_id, plan_id=plan.id, task_id=task_id,
            operation=f"plan_step:{step.get('kind', 'generic')}",
            summary=step.get("title", "")[:255],
            details=[step.get("description", "")[:255]],
            risk=plan.risk, status="approved",
            created_at=now(), consumed_at=now(),
        )
        session.add(approval)
        created.append(approval)
    session.flush()
    return created


def serialize(plan: Plan) -> dict[str, Any]:
    return {
        "id": plan.id,
        "conversation_id": plan.conversation_id,
        "message_id": plan.message_id,
        "task_id": plan.task_id,
        "intent": plan.intent,
        "requires_sandbox": bool(plan.requires_sandbox),
        "title": plan.title,
        "explanation": plan.explanation,
        "risk": plan.risk,
        "steps": list(plan.steps or []),
        "status": plan.status,
        "status_label": STATUS_LABELS.get(plan.status, plan.status),
        "version": plan.version,
        "approved_version": plan.approved_version,
        "created_at": plan.created_at,
        "updated_at": plan.updated_at,
    }
