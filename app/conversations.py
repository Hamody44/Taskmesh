"""Chat conversations: threads of user messages, each spawning an execution.

A conversation is an ordered stream of messages. Every user message creates a
queued Task (the existing execution pipeline: coordinator, executors, sandbox,
Drive, GitHub) linked back to the message. Assistant replies are derived from
the linked task's live state on read, so results appear without write-back.
Follow-up messages carry recent conversation history as model context and
inherit the GitHub/sandbox options of the conversation's last execution.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import github_connector
from .models import Conversation, Message, Task
from .tasks import create_task, now, serialize_task as create_task_dict

CONTEXT_TURNS = 4          # recent exchanges carried into the model prompt
TURN_CLIP = 1500           # per-message clip in the context


def _clip(text: str | None, budget: int = TURN_CLIP) -> str:
    text = (text or "").strip()
    return text if len(text) <= budget else text[:budget] + "\n… [تم الاقتطاع]"


def _context_block(messages: list[tuple[Message, Task | None]]) -> str:
    """Render the last few exchanges (user text + task outcome) as prompt
    context, bounded by the global prompt budget."""
    recent = messages[-CONTEXT_TURNS:]
    if not recent:
        return ""
    lines = ["سياق المحادثة السابقة (للاستمرارية فقط — ردّ على الطلب الأخير):"]
    for message, task in recent:
        lines.append(f"[المستخدم]: {_clip(message.text, TURN_CLIP // 2)}")
        if task is not None:
            outcome = task.result if task.status == "completed" else task.error
            state = {
                "queued": "بانتظار التنفيذ", "running": "قيد التنفيذ الآن",
                "completed": "تم", "failed": "فشل",
                "retry_wait": "بانتظار إعادة المحاولة", "sandbox_wait": "بانتظار بيئة التنفيذ",
            }.get(task.status, task.status)
            if outcome:
                lines.append(f"[الرد السابق] ({state}): {_clip(outcome)}")
            else:
                lines.append(f"[الرد السابق]: {state}")
    lines.append("الرسالة الجديدة:")
    return "\n".join(lines)


def create_conversation(session: Session, title: str = "") -> Conversation:
    conversation = Conversation(
        id=str(uuid.uuid4()), title=title.strip()[:255],
        created_at=now(), updated_at=now(),
    )
    session.add(conversation)
    session.flush()
    return conversation


def get_conversation(session: Session, conversation_id: str) -> Conversation | None:
    return session.get(Conversation, conversation_id)


def _latest_task(session: Session, conversation_id: str) -> Task | None:
    return session.scalars(
        select(Task).where(Task.conversation_id == conversation_id)
        .order_by(Task.created_at.desc()).limit(1)
    ).first()


def list_conversations(session: Session, limit: int = 100) -> list[dict]:
    rows = session.scalars(
        select(Conversation).order_by(Conversation.updated_at.desc().nullslast(),
                                      Conversation.created_at.desc())
        .limit(max(1, min(limit, 200)))
    ).all()
    result = []
    for conversation in rows:
        last_message = session.scalars(
            select(Message).where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at.desc()).limit(1)
        ).first()
        last_task = (
            session.get(Task, last_message.task_id) if last_message and last_message.task_id else None
        )
        active = session.scalar(
            select(Task.id).where(
                Task.conversation_id == conversation.id,
                Task.status.in_(["queued", "running", "retry_wait", "sandbox_wait"]),
            ).limit(1)
        )
        result.append({
            "id": conversation.id,
            "title": conversation.title or (last_message.text[:80] if last_message else ""),
            "created_at": conversation.created_at,
            "updated_at": conversation.updated_at or conversation.created_at,
            "last_message": last_message.text[:140] if last_message else "",
            "last_status": last_task.status if last_task else None,
            "active": bool(active),
        })
    return result


def get_thread(session: Session, conversation_id: str) -> dict | None:
    conversation = get_conversation(session, conversation_id)
    if conversation is None:
        return None
    messages = session.scalars(
        select(Message).where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc())
    ).all()
    timeline = []
    for message in messages:
        task = session.get(Task, message.task_id) if message.task_id else None
        timeline.append({
            "id": message.id,
            "role": message.role,
            "text": message.text,
            "created_at": message.created_at,
            "task_id": message.task_id,
            "task_status": task.status if task else None,
            "task": create_task_dict(session, task) if task else None,
        })
    return {
        "id": conversation.id,
        "title": conversation.title,
        "created_at": conversation.created_at,
        "updated_at": conversation.updated_at,
        "messages": timeline,
    }


def add_message(session: Session, conversation_id: str, text: str,
                github_repo: str | None = None, github_branch: str | None = None,
                github_read_paths: list[str] | None = None,
                github_write_path: str | None = None,
                sandbox: bool | None = None,
                parent_task_id: str | None = None,
                extra_prompt: str = "",
                requested_provider: str | None = None,
                execution_mode: str | None = None,
                request_id: str | None = None) -> tuple[Message, Task, bool]:
    """Add a user message and its execution task. Returns (message, task,
    duplicate): duplicate is True when an idempotent retry (same request_id)
    returned the original message instead of spawning a new task."""
    conversation = get_conversation(session, conversation_id)
    if conversation is None:
        raise LookupError("المحادثة غير موجودة")
    text = text.strip()
    if not text:
        raise ValueError("نص الرسالة مطلوب")

    if request_id:
        existing = session.execute(
            select(Message).where(
                Message.conversation_id == conversation_id,
                Message.request_id == request_id,
            ).order_by(Message.created_at.desc()).limit(1)
        ).scalar_one_or_none()
        if existing is not None and existing.task_id:
            task = session.get(Task, existing.task_id)
            if task is not None:
                return existing, task, True

    history = session.execute(
        select(Message, Task).outerjoin(Task, Task.id == Message.task_id)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc())
    ).all()
    context = _context_block([(m, t) for m, t in history])
    prompt = (f"{context}\n{text}" if context else text) + extra_prompt

    inherit = _latest_task(session, conversation_id)
    if github_repo is None and inherit is not None and inherit.github_repo \
            and github_connector.github_configured():
        github_repo = inherit.github_repo
        github_branch = inherit.github_branch
        github_read_paths = list(inherit.github_read_paths or [])
        github_write_path = inherit.github_write_path

    from . import plans as plan_service
    from . import fastpath
    from .config import get_settings
    from .intent import classify_intent

    decision = classify_intent(text)
    task = create_task(
        session, prompt,
        github_repo=github_repo, github_branch=github_branch,
        github_read_paths=github_read_paths, github_write_path=github_write_path,
        parent_task_id=parent_task_id, sandbox=bool(sandbox),
        detect_text=text, conversation_id=conversation_id,
        requested_provider=requested_provider, execution_mode=execution_mode,
    )
    plan = None
    force_sandbox = execution_mode in ("sandbox", "validate")
    force_ai = execution_mode in ("ai_only", "explain_only")
    fast_path = (
        get_settings().enable_ai_fast_path
        and not force_sandbox
        and not bool(sandbox)
        and (decision["mode"] == "ai_only" or force_ai)
    )
    if fast_path:
        task.status = fastpath.FAST_STATUS
        session.flush()
    if not fast_path:
        needs_plan = force_sandbox or (
            plan_service.plan_required(decision["intent"]) and bool(task.sandbox)
        )
        if needs_plan:
            plan = plan_service.create_plan(
                session, conversation_id=conversation_id, message_id=None,
                task_id=task.id, intent=decision["intent"],
                requires_sandbox=bool(task.sandbox), has_repo=bool(github_repo),
            )
            task.plan_id = plan.id
            session.flush()
    message = Message(
        id=str(uuid.uuid4()), conversation_id=conversation_id, role="user",
        text=text, task_id=task.id, created_at=now(),
        request_id=request_id or None,
    )
    session.add(message)
    conversation.updated_at = now()
    if not conversation.title:
        conversation.title = text[:255]
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        if not request_id:
            raise
        existing = session.execute(
            select(Message).where(
                Message.conversation_id == conversation_id,
                Message.request_id == request_id,
            ).order_by(Message.created_at.desc()).limit(1)
        ).scalar_one_or_none()
        if existing is not None and existing.task_id:
            task = session.get(Task, existing.task_id)
            if task is not None:
                return existing, task, True
        raise
    return message, task, False


def delete_conversation(session: Session, conversation_id: str) -> bool:
    conversation = get_conversation(session, conversation_id)
    if conversation is None:
        return False
    for message in session.scalars(
        select(Message).where(Message.conversation_id == conversation_id)
    ).all():
        session.delete(message)
    session.delete(conversation)
    session.flush()
    return True
