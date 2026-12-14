"""FastAPI web application for workshop.

Endpoints create, list, and view AI tasks, upload task artifacts to Google
Drive, and drive the OAuth web authorization flow. The worker is a separate
process and does all model execution and Drive saving.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import time
import sys
import tempfile
import urllib.parse
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import (Depends, FastAPI, File, Form, Header, HTTPException,
                     Request, UploadFile)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, object_session, sessionmaker

from . import drive, tasks as task_service
from .allowlist import configured_model_problems
from .intent import classify_intent
from .config import get_settings
from .db import get_session, init_db
from .models import AppState, Message, SandboxFile, SandboxJob, Task


def task_to_dict(task: Task) -> dict[str, Any]:
    """Serialize with the shared task serializer; sandbox_job needs the
    object's session, which detached instances do not have."""
    return task_service.serialize_task(object_session(task), task)


class TaskCreate(BaseModel):
    prompt: str = Field(min_length=1, max_length=get_settings().max_prompt_chars)
    github_repo: str | None = None
    github_branch: str | None = None
    github_read_paths: list[str] = Field(default_factory=list, max_length=10)
    github_write_path: str | None = None
    sandbox: bool = False


def _sandbox_job_dict(task: Task) -> dict[str, Any] | None:
    """Latest sandbox execution of the task (script, status, output) for the
    execution screen in the UI."""
    if not task.sandbox:
        return None
    session = object_session(task)
    if session is None:
        return None
    job = session.scalars(
        select(SandboxJob).where(SandboxJob.task_id == task.id)
        .order_by(SandboxJob.created_at.desc()).limit(1)
    ).first()
    if job is None:
        return None
    return {
        "id": job.id, "status": job.status, "script": job.script,
        "output": job.output, "error": job.error, "exit_code": job.exit_code,
        "attempt_count": job.attempt_count, "max_attempts": job.max_attempts,
        "worker_id": job.worker_id,
    }


class TaskOut(BaseModel):
    id: str
    prompt: str
    status: str
    executor: str | None = None
    recommended_executor: str | None = None
    recommended_model: str | None = None
    result: str | None = None
    error: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    attempt_count: int = 0
    max_attempts: int = 3
    next_attempt_at: str | None = None
    drive_file_id: str | None = None
    drive_link: str | None = None
    drive_status: str = "not_ready"
    drive_error: str | None = None
    drive_artifacts: list[dict[str, Any]] = []
    github_repo: str | None = None
    github_read_paths: list[str] = []
    github_write_path: str | None = None
    github_status: str = "not_ready"
    github_link: str | None = None
    github_error: str | None = None
    github_branch: str | None = None
    sandbox: bool = False
    sandbox_job: dict[str, Any] | None = None
    parent_task_id: str | None = None


class ArtifactOut(BaseModel):
    id: str
    name: str
    webViewLink: str


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    settings.validate_database()
    for problem in configured_model_problems(settings):
        print(f"workshop: configuration problem: {problem}", file=sys.stderr)
    init_db()
    from .media.bootstrap import register_configured_providers

    for name in register_configured_providers(settings):
        print(f"workshop: media provider enabled: {name}")
    discord_task = None
    if settings.enable_discord_bot:
        from .discord_bot import start_discord_bot, stop_discord_bot

        discord_task = await start_discord_bot(settings)
    try:
        yield
    finally:
        if discord_task is not None:
            await stop_discord_bot(discord_task)


app = FastAPI(title="workshop", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def limit_body_size(request: Request, call_next):
    settings = get_settings()
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > settings.max_body_bytes:
        from fastapi.responses import JSONResponse

        return JSONResponse({"detail": "الطلب كبير جدًا"}, status_code=413)
    return await call_next(request)


settings = get_settings()
origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
if origins != ["*"]:
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])
else:
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])




# ---------- remote sandbox workers (token-authenticated, fail closed) ----------

def require_worker_token(
    x_worker_token: str | None = Header(default=None, include_in_schema=False),
) -> None:
    """Shared-secret check for sandbox worker endpoints. With WORKER_TOKEN
    unset or empty the API is disabled entirely (fail closed)."""
    expected = get_settings().worker_token
    if not expected:
        raise HTTPException(status_code=503, detail="خدمة بيئة التنفيذ غير مفعّلة على الخادم")
    if not x_worker_token or not secrets.compare_digest(x_worker_token, expected):
        raise HTTPException(status_code=401, detail="رمز عامل بيئة التنفيذ غير صالح")


def _finalize_media_processing(session: Session, task_id: str,
                               files: list[tuple[str, Any]]) -> None:
    """Media processing outputs: validate sandbox files and complete the
    tracking MediaJob. Best-effort — never breaks the sandbox flow."""
    try:
        from .media.processing import finalize_processing_result

        finalize_processing_result(session, task_id, files)
    except Exception:
        pass


def _finalize_media_processing_batch(session: Session,
                                     pending: list[tuple[str, str, Any]]) -> None:
    from collections import defaultdict

    grouped: dict[str, list[tuple[str, Any]]] = defaultdict(list)
    for task_id, filename, data in pending:
        grouped[task_id].append((filename, data))
    for task_id, files in grouped.items():
        _finalize_media_processing(session, task_id, files)


class WorkerClaimBody(BaseModel):
    worker_id: str | None = Field(default=None, max_length=255)


class SandboxResultBody(BaseModel):
    job_id: str = Field(min_length=1, max_length=64)
    exit_code: int
    output: str | None = Field(default=None, max_length=200_000)
    error: str | None = Field(default=None, max_length=5000)
    worker_id: str | None = Field(default=None, max_length=255)


class SandboxProgressBody(BaseModel):
    job_id: str = Field(min_length=1, max_length=64)
    output: str = Field(default="", max_length=100_000)
    worker_id: str | None = Field(default=None, max_length=255)
    seq: int | None = Field(default=None, ge=0, le=10**9)
    key: str | None = Field(default=None, max_length=140)


class SandboxFileBody(BaseModel):
    job_id: str = Field(min_length=1, max_length=64)
    filename: str = Field(min_length=1, max_length=255)
    content_b64: str = Field(min_length=1, max_length=20_000_000)
    worker_id: str | None = Field(default=None, max_length=255)


@app.post("/api/worker/sandbox/claim", dependencies=[Depends(require_worker_token)])
def worker_sandbox_claim(payload: WorkerClaimBody | None = None,
                         session: Session = Depends(get_session)) -> Any:
    """A remote sandbox worker leases one queued script execution."""
    worker_id = (payload.worker_id if payload else None) or ""
    job = task_service.claim_sandbox_job(session, worker_id)
    session.commit()
    if job is None:
        return {"job": None}
    task = session.get(Task, job.task_id)
    body = {
        "job": {
            "id": job.id,
            "task_id": job.task_id,
            "github_repo": (task.github_repo if task else None) or None,
            "github_branch": (task.github_branch if task else None) or None,
            "script": job.script,
            "attempt_count": job.attempt_count,
            "max_attempts": job.max_attempts,
        }
    }
    if job.media_artifact_ids:
        from .media.processing import claim_input_files

        body["job"]["input_files"] = claim_input_files(session, job.media_artifact_ids)
    return body


@app.post("/api/worker/sandbox/progress", dependencies=[Depends(require_worker_token)])
def worker_sandbox_progress(payload: SandboxProgressBody,
                            session: Session = Depends(get_session)) -> Any:
    """Live output tail for a running job, streamed by the bridge while it
    polls ai-sandbox's async execution. Best-effort: unknown or finished jobs
    are reported, never fatal."""
    job = task_service.update_sandbox_progress(
        session, payload.job_id, payload.output, payload.worker_id, payload.seq
    )
    session.commit()
    if job is None:
        raise HTTPException(status_code=404, detail="مهمة التنفيذ غير موجودة أو انتهت")
    return {"ok": True}


@app.post("/api/worker/sandbox/files", dependencies=[Depends(require_worker_token)])
def worker_sandbox_files(payload: SandboxFileBody,
                         session: Session = Depends(get_session)) -> Any:
    """The bridge uploads one non-text output file after a successful run."""
    try:
        data = base64.b64decode(payload.content_b64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="محتوى الملف غير صالح")
    try:
        stored = task_service.store_sandbox_file(
            session, payload.job_id, payload.filename, data
        )
    except ValueError as exc:
        code = 413 if "الحد المسموح" in str(exc) else 400
        raise HTTPException(status_code=code, detail=str(exc))
    if stored is None:
        raise HTTPException(status_code=404, detail="مهمة التنفيذ غير موجودة")
    _finalize_media_processing(session, stored.task_id,
                               [(stored.filename, stored.data)])
    session.commit()
    return {"ok": True, "file_id": stored.id, "filename": stored.filename}


@app.get("/api/files/{file_id}/download")
def download_sandbox_file(file_id: str, session: Session = Depends(get_session)) -> Response:
    """Download a sandbox output file by id. No filesystem paths are exposed."""
    stored = session.get(SandboxFile, file_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="الملف غير موجود")
    quoted = urllib.parse.quote(stored.filename)
    return Response(
        content=stored.data,
        media_type=stored.kind,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )


class HeartbeatBody(BaseModel):
    worker_id: str | None = Field(default=None, max_length=255)
    active_jobs: int = Field(default=0, ge=0, le=1000)
    sandbox_active: int | None = Field(default=None, ge=0)
    sandbox_queued: int | None = Field(default=None, ge=0)
    sandbox_mode: str | None = Field(default=None, max_length=20)
    sandbox_ok: bool | None = None
    last_latency_ms: int | None = Field(default=None, ge=0)
    sandbox_max_concurrent: int | None = Field(default=None, ge=1)


HEARTBEAT_KEY = "sandbox_bridge_heartbeat"


@app.post("/api/worker/sandbox/heartbeat", dependencies=[Depends(require_worker_token)])
def worker_sandbox_heartbeat(payload: HeartbeatBody,
                             session: Session = Depends(get_session)) -> Any:
    """The sandbox-bridge reports liveness plus the sandbox's health snapshot.
    Only the latest record is kept (one AppState row, overwritten)."""
    record = {
        "ts": round(time.time(), 3),
        "w": (payload.worker_id or "")[:40],
        "a": payload.active_jobs,
        "s": payload.sandbox_active,
        "q": payload.sandbox_queued,
        "m": payload.sandbox_mode,
        "ok": payload.sandbox_ok,
        "l": payload.last_latency_ms,
        "mc": payload.sandbox_max_concurrent,
    }
    value = json.dumps(record, separators=(",", ":"))[:255]
    state = session.get(AppState, HEARTBEAT_KEY)
    if state is None:
        session.add(AppState(key=HEARTBEAT_KEY, value=value))
    else:
        state.value = value
    session.commit()
    return {"ok": True}


@app.get("/api/sandbox/health")
def sandbox_health(session: Session = Depends(get_session)) -> Any:
    """Read-only bridge/sandbox status for the private owner. Response keys
    are additive-only: extra keys describe the live sandbox jobs."""
    state = session.get(AppState, HEARTBEAT_KEY)
    if state is None:
        return {"status": "bridge_disconnected", "bridge": None}
    record = json.loads(state.value)
    stale = time.time() - record.get("ts", 0) > get_settings().sandbox_heartbeat_stale_seconds
    bridge = {
        "worker_id": record.get("w"), "active_jobs": record.get("a"),
        "sandbox_active": record.get("s"), "sandbox_queued": record.get("q"),
        "sandbox_mode": record.get("m"), "sandbox_ok": record.get("ok"),
        "last_latency_ms": record.get("l"),
        "sandbox_max_concurrent": record.get("mc"),
        "last_heartbeat": record.get("ts"),
    }
    if stale:
        return {"status": "bridge_disconnected", "stale": True, "bridge": bridge}
    if record.get("ok") is False:
        status = "sandbox_unavailable"
    elif (record.get("q") or 0) > 0 and (record.get("s") or 0) >= (record.get("mc") or 1):
        status = "sandbox_overloaded"
    else:
        status = "healthy"

    current = time.time()
    job_counts: dict[str, int] = {}
    jobs = []
    for job_status, count in session.execute(
        select(SandboxJob.status, func.count()).group_by(SandboxJob.status)
    ):
        job_counts[job_status] = count
    running = session.scalars(
        select(SandboxJob)
        .where(SandboxJob.status.in_(["queued", "running"]))
        .order_by(SandboxJob.created_at.desc())
        .limit(20)
    ).all()
    for job in running:
        jobs.append({
            "id": job.id, "task_id": job.task_id, "status": job.status,
            "created_at": job.created_at, "updated_at": job.updated_at,
            "age_seconds": round(max(0.0, current - (job.created_at or current)), 1),
            "attempt_count": job.attempt_count,
            "worker_id": job.worker_id,
            "has_partial_output": bool(job.partial_output),
        })
    return {"status": status, "bridge": bridge, "job_counts": job_counts, "jobs": jobs}


@app.get("/api/usage")
def usage_overview(session: Session = Depends(get_session)) -> Any:
    """Aggregate usage statistics for the monitoring view: counts and
    durations only — never prompt text, results, errors, or credentials."""
    from . import usage as usage_service

    return usage_service.usage_summary(session)


@app.post("/api/worker/sandbox/files/batch", dependencies=[Depends(require_worker_token)])
async def worker_sandbox_files_batch(job_id: str = Form(...),
                                     files: list[UploadFile] = File(...),
                                     session: Session = Depends(get_session)) -> Any:
    """Binary multipart upload of several output files in one request.
    Oversized or rejected files are skipped with a reason, never fatal."""
    settings = get_settings()
    stored, skipped, pending_files = [], [], []
    for upload in files[: settings.sandbox_max_files * 2]:
        name = os.path.basename(upload.filename or "")
        data = await upload.read(settings.sandbox_max_file_bytes + 1)
        if len(data) > settings.sandbox_max_file_bytes:
            skipped.append({"filename": name, "reason": "too large"})
            continue
        try:
            saved = task_service.store_sandbox_file(session, job_id, name, data)
            session.flush()
        except ValueError as exc:
            skipped.append({"filename": name, "reason": str(exc)})
            continue
        if saved is None:
            skipped.append({"filename": name, "reason": "unknown job"})
            continue
        stored.append({"file_id": saved.id, "filename": saved.filename})
        pending_files.append((saved.task_id, saved.filename, saved.data))
    _finalize_media_processing_batch(session, pending_files)
    session.commit()
    return {"ok": True, "stored": stored, "skipped": skipped}


@app.post("/api/worker/sandbox/result", dependencies=[Depends(require_worker_token)])
def worker_sandbox_result(payload: SandboxResultBody,
                          session: Session = Depends(get_session)) -> Any:
    """A remote sandbox worker reports success (exit 0), failure, or a crash."""
    output = payload.output if payload.exit_code == 0 else None
    error = payload.error
    if payload.exit_code != 0 and not error:
        error = f"خرج السكربت بالرمز {payload.exit_code}"
    job = task_service.complete_sandbox_job(
        session, payload.job_id, payload.exit_code, output, payload.worker_id
    ) if payload.exit_code == 0 else task_service.fail_sandbox_job(
        session, payload.job_id, error or "", payload.worker_id
    )
    session.commit()
    if job is None:
        raise HTTPException(status_code=404, detail="مهمة التنفيذ غير موجودة")
    return {"status": job.status}


# ---------- chat conversations ----------

class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=255)


class ChatMessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=get_settings().max_prompt_chars)
    github_repo: str | None = None
    github_branch: str | None = None
    github_read_paths: list[str] = Field(default_factory=list, max_length=10)
    github_write_path: str | None = None
    sandbox: bool | None = None
    model_mode: str = Field(default="auto", max_length=20)
    execution_mode: str = Field(default="auto", max_length=20)
    request_id: str | None = Field(default=None, max_length=80)


_EXECUTION_MODES = {"auto", "ai_only", "explain_only", "sandbox", "validate"}
_MODEL_MODES = {"auto", "gemini", "cloudflare", "openrouter", "custom"}


def _validated_controls(payload: ChatMessageBody) -> tuple[str | None, str | None]:
    """Server-side validation of per-message controls: an unknown or
    unconfigured provider is rejected with a clear error instead of being
    silently replaced (the free-model allowlist stays authoritative)."""
    if payload.execution_mode not in _EXECUTION_MODES:
        raise HTTPException(status_code=422, detail="وضع التنفيذ غير معروف")
    mode = payload.model_mode if payload.model_mode in _MODEL_MODES else None
    if payload.model_mode not in _MODEL_MODES:
        raise HTTPException(status_code=422, detail="المزوّد غير معروف")
    if mode and mode != "auto":
        from .allowlist import enabled_executors

        if mode not in enabled_executors():
            raise HTTPException(
                status_code=422,
                detail=f"المزوّد {mode} غير مفعّل حاليًا؛ اختر Auto أو فعّله أولًا",
            )
    requested = None if mode in (None, "auto") else mode
    execution = None if payload.execution_mode == "auto" else payload.execution_mode
    return requested, execution


@app.get("/api/conversations")
def list_conversations(limit: int = 100, session: Session = Depends(get_session)) -> Any:
    from . import conversations as chat

    return chat.list_conversations(session, limit=limit)


@app.post("/api/conversations", status_code=201)
def create_conversation(payload: ConversationCreate | None = None,
                        session: Session = Depends(get_session)) -> Any:
    from . import conversations as chat

    conversation = chat.create_conversation(
        session, (payload.title if payload else "") or ""
    )
    session.commit()
    return {"id": conversation.id, "title": conversation.title,
            "created_at": conversation.created_at}


@app.get("/api/conversations/{conversation_id}")
def get_conversation(conversation_id: str, session: Session = Depends(get_session)) -> Any:
    from . import conversations as chat

    thread = chat.get_thread(session, conversation_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="المحادثة غير موجودة")
    return thread


def _start_fast_if_pending(session: Session, task: Any) -> None:
    """Launch the AI fast path for a just-committed ai_only task; the task row
    must be committed first so the background thread can see and reserve it."""
    from . import fastpath

    if task.status != fastpath.FAST_STATUS:
        return
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False, autoflush=False)
    fastpath.start_fast_task(factory, session, task)
    fastpath.prune()
    try:
        session.refresh(task)
    except Exception:
        pass


@app.post("/api/conversations/{conversation_id}/messages", status_code=201)
def post_chat_message(conversation_id: str, payload: ChatMessageBody,
                      session: Session = Depends(get_session)) -> Any:
    """Send a message into a conversation: it is queued for execution and the
    result streams back into the thread. GitHub/sandbox options default to the
    conversation's previous execution."""
    from . import conversations as chat

    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="نص الرسالة مطلوب")
    repo, branch, read_paths, write_path = _validated_github_fields(
        TaskCreate(prompt=payload.text, github_repo=payload.github_repo,
                   github_branch=payload.github_branch,
                   github_read_paths=payload.github_read_paths,
                   github_write_path=payload.github_write_path)
    )
    requested_provider, execution_mode = _validated_controls(payload)
    extra_prompt = ""
    if repo:
        extra_prompt = "\n\n" + _github_context_block(
            repo, read_paths, get_settings(), ref=branch
        )
    try:
        message, task, duplicate = chat.add_message(
            session, conversation_id, text,
            github_repo=repo, github_branch=branch, github_read_paths=read_paths,
            github_write_path=write_path, sandbox=payload.sandbox,
            extra_prompt=extra_prompt,
            requested_provider=requested_provider, execution_mode=execution_mode,
            request_id=payload.request_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    session.commit()
    if duplicate:
        return {"message_id": message.id, "task": task_to_dict(task),
                "intent": classify_intent(text), "plan": None,
                "duplicate": True}
    _start_fast_if_pending(session, task)
    plan_dict = None
    if task.plan_id:
        from . import plans as plan_service

        plan = plan_service.get_plan(session, task.plan_id)
        plan_dict = plan_service.serialize(plan) if plan else None
    return {"message_id": message.id, "task": task_to_dict(task),
            "intent": classify_intent(text), "plan": plan_dict,
            "duplicate": False}


@app.post("/api/conversations/{conversation_id}/messages/with-file", status_code=201)
async def post_chat_message_with_file(
    conversation_id: str,
    text: str = Form(...),
    file: UploadFile = File(...),
    request_id: str | None = Form(default=None, max_length=80),
    session: Session = Depends(get_session),
) -> Any:
    """A chat message with an attached file: text content is appended to the
    message prompt and the file is saved as a Drive artifact."""
    from . import conversations as chat

    text = (text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="نص الرسالة مطلوب")
    settings = get_settings()
    data = await file.read()
    if len(data) > settings.max_body_bytes:
        raise HTTPException(status_code=413, detail="الملف كبير جدًا")
    filename = os.path.basename(file.filename or "attachment")
    message_text = text + _attachment_block(filename, data, text, settings)
    try:
        message, task, duplicate = chat.add_message(
            session, conversation_id, message_text, request_id=request_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not duplicate:
        temp_path: str | None = None
        suffix = os.path.splitext(filename)[1][:16]
        try:
            with tempfile.NamedTemporaryFile(prefix="workshop-attach-", suffix=suffix, delete=False) as handle:
                handle.write(data)
                temp_path = handle.name
            try:
                task_service.upload_task_artifact(task.id, temp_path)
            except Exception:
                pass
        finally:
            if temp_path:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass
    session.commit()
    if duplicate:
        return {"message_id": message.id, "task": task_to_dict(task),
                "intent": classify_intent(text), "plan": None,
                "duplicate": True}
    _start_fast_if_pending(session, task)
    plan_dict = None
    if task.plan_id:
        from . import plans as plan_service

        plan = plan_service.get_plan(session, task.plan_id)
        plan_dict = plan_service.serialize(plan) if plan else None
    return {"message_id": message.id, "task": task_to_dict(task),
            "intent": classify_intent(text), "plan": plan_dict,
            "duplicate": False}


@app.get("/api/conversations/{conversation_id}/messages/{message_id}/stream")
def stream_chat_message(conversation_id: str, message_id: str,
                        session: Session = Depends(get_session)) -> Any:
    """SSE stream of an ai_only assistant reply: partial tokens while the fast
    path runs, then one final event when the task reaches a terminal state.
    Sandbox messages are followed through the normal task status instead."""
    from . import fastpath

    message = session.get(Message, message_id)
    if message is None or message.conversation_id != conversation_id:
        raise HTTPException(status_code=404, detail="الرسالة غير موجودة")
    task = session.get(Task, message.task_id) if message.task_id else None
    if task is None:
        raise HTTPException(status_code=404, detail="لا توجد مهمة مرتبطة بالرسالة")
    if task.sandbox:
        raise HTTPException(
            status_code=409,
            detail="رسائل بيئة التنفيذ تُتابَع من حالة المهمة",
        )
    task_id = task.id
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False, autoflush=False)

    def event(name: str, data: dict[str, Any]) -> str:
        return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    def generate():
        sent = 0
        last_status: str | None = None
        deadline = time.time() + 900.0
        while time.time() < deadline:
            with factory() as db:
                current = db.get(Task, task_id)
                if current is None:
                    break
                status = current.status
                text = fastpath.partial_text(task_id) or (current.result or "")
                if len(text) > sent:
                    yield event("partial", {"text": text[sent:]})
                    sent = len(text)
                if status != last_status:
                    yield event("status", {"status": status})
                    last_status = status
                if status in ("completed", "failed"):
                    final = current.result or ""
                    if len(final) > sent:
                        yield event("partial", {"text": final[sent:]})
                    yield event("done", {"status": status, "result": final,
                                         "error": current.error})
                    return
            time.sleep(0.25)
        yield event("done", {"status": "failed", "result": "",
                             "error": "انتهت مهلة المتابعة"})

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.delete("/api/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, session: Session = Depends(get_session)) -> Any:
    from . import conversations as chat

    if not chat.delete_conversation(session, conversation_id):
        raise HTTPException(status_code=404, detail="المحادثة غير موجودة")
    session.commit()
    return {"deleted": True}


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "app": "workshop"}


# ---------- interactive terminal (private owner; ENABLE_INTERACTIVE_TERMINAL) ----------

class TerminalExecBody(BaseModel):
    session_id: str | None = Field(default=None, max_length=16)
    command: str = Field(min_length=1, max_length=20_000)
    timeout: int = Field(default=120, ge=1, le=300)


@app.get("/api/terminal/status")
def terminal_status() -> dict[str, bool]:
    from . import terminal

    return {"enabled": terminal.enabled()}


@app.post("/api/terminal/session")
def terminal_new_session() -> Any:
    from . import terminal

    if not terminal.enabled():
        raise HTTPException(
            status_code=503,
            detail="الطرفية معطّلة — اضبط ENABLE_INTERACTIVE_TERMINAL=true و SANDBOX_URL على الخادم",
        )
    try:
        return {"session_id": terminal.create_session()}
    except terminal.TerminalError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/terminal/exec")
def terminal_exec(payload: TerminalExecBody) -> Any:
    """Run one shell command in ai-sandbox on behalf of the owner. The command
    is forwarded as-is; the sandbox token stays on the server."""
    from . import terminal

    if not terminal.enabled():
        raise HTTPException(
            status_code=503,
            detail="الطرفية معطّلة — اضبط ENABLE_INTERACTIVE_TERMINAL=true و SANDBOX_URL على الخادم",
        )
    try:
        session_id = payload.session_id or terminal.create_session()
        result = terminal.exec_command(session_id, payload.command, payload.timeout)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except terminal.TerminalError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {**result, "session_id": session_id}


@app.delete("/api/terminal/session/{session_id}")
def terminal_delete_session(session_id: str) -> Any:
    from . import terminal

    if not terminal.enabled():
        raise HTTPException(
            status_code=503,
            detail="الطرفية معطّلة — اضبط ENABLE_INTERACTIVE_TERMINAL=true و SANDBOX_URL على الخادم",
        )
    try:
        terminal.delete_session(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except terminal.TerminalError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"deleted": True}


@app.get("/api/providers")
def providers_status(session: Session = Depends(get_session)) -> Any:
    """Workshop team panel: coordinator + worker states, no credentials."""
    return task_service.provider_status(session)


@app.get("/api/github/status")
def github_status() -> dict[str, bool]:
    from . import github_connector

    return {"configured": github_connector.github_configured()}


@app.get("/api/github/branches")
def github_branches(repo: str) -> list[dict[str, Any]]:
    """Branches of the selected repository; fills the branch picker."""
    from . import github_connector

    if not github_connector.github_configured():
        raise HTTPException(
            status_code=503, detail="موصّل GitHub غير مضبوط على الخادم (GITHUB_TOKEN)"
        )
    try:
        repo = github_connector.validate_repo(repo)
        return github_connector.list_branches(repo)
    except github_connector.GitHubError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/github/repos")
def github_repos() -> list[dict[str, Any]]:
    """Repositories the configured token can access; fills the repo picker.
    Never exposes the token itself."""
    from . import github_connector

    if not github_connector.github_configured():
        raise HTTPException(
            status_code=503, detail="موصّل GitHub غير مضبوط على الخادم (GITHUB_TOKEN)"
        )
    try:
        return github_connector.list_user_repos()
    except github_connector.GitHubError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


class ReplyCreate(BaseModel):
    message: str = Field(min_length=1, max_length=get_settings().max_prompt_chars)


def _reply_prompt(parent: Task, message: str, settings: Any) -> str:
    """Build a continuation prompt from the parent task and the reply."""

    def clip(text: str | None, budget: int) -> str:
        text = text or ""
        return text if len(text) <= budget else text[:budget] + "\n… [تم الاقتطاع]"

    total = settings.max_prompt_chars
    msg = f"طلب المتابعة:\n{message}"
    original = f"المهمة الأصلية ({parent.id}):\n{clip(parent.prompt, total // 3)}"
    outcome = parent.result if parent.status == "completed" else parent.error
    label = "النتيجة السابقة" if parent.status == "completed" else "حالة المهمة السابقة"
    previous = f"{label}:\n{clip(outcome, total // 3)}" if outcome else ""
    parts = [p for p in (msg, original, previous) if p]
    combined = "\n\n".join(parts)
    if len(combined) > total:
        combined = combined[:total] + "\n… [تم الاقتطاع]"
    return combined


@app.post("/api/tasks/{task_id}/reply", status_code=201, response_model=TaskOut)
def reply_to_task(task_id: str, payload: ReplyCreate,
                  session: Session = Depends(get_session)) -> Any:
    """Create a continuation task for an existing task: the reply prompt
    carries the original task, its outcome, and the follow-up request. The
    reply enters the same queue; if the parent used a GitHub repo, the reply
    reads the same repo for context (but does not reuse the write path)."""
    parent = task_service.get_task(session, task_id)
    if parent is None:
        raise HTTPException(status_code=404, detail="المهمة غير موجودة")
    message = payload.message.strip()
    if not message:
        raise HTTPException(status_code=422, detail="نص المتابعة مطلوب")
    settings = get_settings()
    prompt = _reply_prompt(parent, message, settings)
    repo = parent.github_repo or None
    branch = parent.github_branch or None
    if repo:
        prompt = f"{prompt}\n\n{_github_context_block(repo, list(parent.github_read_paths or []), settings, ref=branch)}"
    task = task_service.create_task(
        session, prompt, github_repo=repo, github_branch=branch,
        github_read_paths=list(parent.github_read_paths or []),
        parent_task_id=parent.id,
        sandbox=False, detect_text=message,
    )
    return task_to_dict(task)


def _validated_github_fields(payload: TaskCreate) -> tuple[str | None, str | None, list[str], str | None]:
    from . import github_connector

    def validated(call):
        try:
            return call()
        except github_connector.GitHubError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    repo: str | None = None
    branch: str | None = None
    read_paths: list[str] = []
    write_path: str | None = None
    if payload.github_repo:
        repo = validated(lambda: github_connector.validate_repo(payload.github_repo))
    if payload.github_branch:
        branch = validated(lambda: github_connector.validate_branch(payload.github_branch))
    if payload.github_read_paths:
        if not repo:
            raise HTTPException(
                status_code=422, detail="تحديد مسارات القراءة يتطلب github_repo"
            )
        read_paths = [validated(lambda p=p: github_connector.validate_path(p)) for p in payload.github_read_paths]
    if payload.github_write_path:
        if not repo:
            raise HTTPException(
                status_code=422, detail="تحديد مسار الكتابة يتطلب github_repo"
            )
        write_path = validated(lambda: github_connector.validate_path(payload.github_write_path))
    return repo, branch, read_paths, write_path


def _github_context_block(repo: str, read_paths: list[str], settings: Any,
                          ref: str | None = None) -> str:
    """Fetch repo files as task context; failures become notes, never errors
    that block submission. With no explicit paths, the whole repository's
    text files are read (bounded by GITHUB_READ_MAX_CHARS)."""
    from . import github_connector

    if not read_paths:
        try:
            body = github_connector.read_repo_files(
                repo, ref=ref, budget_chars=settings.github_read_max_chars
            )
        except Exception as exc:
            return f"[تعذر قراءة مستودع {repo}: {exc}]"
        if not body:
            return f"[مستودع {repo}: لا توجد ملفات نصية قابلة للقراءة]"
        return f"سياق من مستودع GitHub ({repo}):\n{body}"

    lines: list[str] = []
    budget = max(0, settings.github_read_max_chars)
    for path in read_paths:
        if budget <= 0:
            lines.append(f"[تعذر تضمين {path}: تجاوز حد سياق GitHub]")
            continue
        try:
            content = github_connector.read_file(repo, path, ref=ref)
        except Exception as exc:
            lines.append(f"[تعذر قراءة {path} من {repo}: {exc}]")
            continue
        if len(content) > budget:
            content = content[:budget] + "\n… [تم اقتطاع المحتوى]"
        budget -= len(content)
        lines.append(f"--- محتوى {path} ---\n{content}")
    return f"سياق من مستودع GitHub ({repo}):\n" + "\n\n".join(lines)


def _attachment_block(filename: str, data: bytes, prompt: str, settings: Any) -> str:
    """Text attachments are appended to the prompt; binary ones are only
    named (the file itself is saved as a Drive artifact)."""
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError:
        return f"\n\n[مرفق: {filename} (ملف غير نصي — محفوظ كملف مرفق)]"
    header = f"\n\n--- محتوى الملف المرفق {filename} ---\n"
    if len(prompt) + len(header) + len(content) > settings.max_prompt_chars:
        raise HTTPException(
            status_code=413,
            detail="محتوى الملف النصي أكبر من حد طول المهمة؛ أرفع ملفًا أصغر أو ضع النص المطلوب في المهمة",
        )
    return header + content


@app.post("/api/tasks", status_code=201, response_model=TaskOut)
def create_new_task(payload: TaskCreate, session: Session = Depends(get_session)) -> Any:
    prompt = payload.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=422, detail="نص المهمة مطلوب")
    settings = get_settings()
    repo, branch, read_paths, write_path = _validated_github_fields(payload)
    if repo:
        prompt = f"{prompt}\n\n{_github_context_block(repo, read_paths, settings, ref=branch)}"
    task = task_service.create_task(
        session, prompt, github_repo=repo, github_branch=branch,
        github_read_paths=read_paths, github_write_path=write_path,
        sandbox=payload.sandbox, detect_text=payload.prompt,
    )
    return task_to_dict(task)


@app.post("/api/tasks/with-file", status_code=201, response_model=TaskOut)
async def create_task_with_file(
    prompt: str = Form(...),
    file: UploadFile = File(...),
    session: Session = Depends(get_session),
) -> Any:
    """Create a task with an attached file: text content is appended to the
    prompt and the file is saved as a Drive artifact."""
    prompt = (prompt or "").strip()
    if not prompt:
        raise HTTPException(status_code=422, detail="نص المهمة مطلوب")
    form_prompt = prompt
    settings = get_settings()
    data = await file.read()
    if len(data) > settings.max_body_bytes:
        raise HTTPException(status_code=413, detail="الملف كبير جدًا")
    filename = os.path.basename(file.filename or "attachment")
    prompt = prompt + _attachment_block(filename, data, prompt, settings)

    task = task_service.create_task(session, prompt, detect_text=form_prompt)
    temp_path: str | None = None
    suffix = os.path.splitext(filename)[1][:16]
    try:
        with tempfile.NamedTemporaryFile(prefix="workshop-attach-", suffix=suffix, delete=False) as handle:
            handle.write(data)
            temp_path = handle.name
        try:
            task_service.upload_task_artifact(task.id, temp_path)
        except Exception:
            # The task stands on its own; the artifact upload is best-effort.
            pass
    finally:
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
    session.refresh(task)
    return task_to_dict(task)


@app.get("/api/tasks", response_model=list[TaskOut])
def get_tasks(limit: int = 100, status: str | None = None,
              session: Session = Depends(get_session)) -> Any:
    return [task_to_dict(t) for t in task_service.list_tasks(session, limit=limit, status=status)]


@app.get("/api/tasks/{task_id}", response_model=TaskOut)
def get_task_details(task_id: str, session: Session = Depends(get_session)) -> Any:
    task = task_service.get_task(session, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="المهمة غير موجودة")
    return task_to_dict(task)


@app.post("/api/tasks/{task_id}/cancel", response_model=TaskOut)
def cancel_task(task_id: str, session: Session = Depends(get_session)) -> Any:
    """Cancel a queued or waiting task; releases its reservation if held.

    A task already running keeps its reservation until the in-flight model
    call finishes (success is ignored for a cancelled task) or its lease
    expires, so the executor is never double-booked.
    """
    try:
        task = task_service.cancel_task(session, task_id)
    except ValueError:
        if task_service.get_task(session, task_id) is None:
            raise HTTPException(status_code=404, detail="المهمة غير موجودة")
        raise HTTPException(
            status_code=409,
            detail="المهمة قيد التنفيذ الآن؛ سيُفرج عن الحجز عند انتهاء المحاولة أو انتهاء صلاحية الحجز",
        ) from None
    if task is None:
        raise HTTPException(status_code=404, detail="المهمة غير موجودة")
    return task_to_dict(task)


@app.post("/api/tasks/{task_id}/artifacts", response_model=ArtifactOut)
async def upload_artifact(task_id: str, file: UploadFile = File(...),
                          session: Session = Depends(get_session)) -> Any:
    if task_service.get_task(session, task_id) is None:
        raise HTTPException(status_code=404, detail="المهمة غير موجودة")
    settings = get_settings()
    data = await file.read()
    if len(data) > settings.max_body_bytes:
        raise HTTPException(status_code=413, detail="الملف كبير جدًا")
    safe_name = os.path.basename(file.filename or "artifact")
    suffix = os.path.splitext(safe_name)[1][:16]
    temp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="workshop-artifact-", suffix=suffix, delete=False) as handle:
            handle.write(data)
            temp_path = handle.name
        info = task_service.upload_task_artifact(task_id, temp_path)
    except drive.DriveNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
    return ArtifactOut(id=info["id"], name=info["name"], webViewLink=info.get("webViewLink", ""))


@app.get("/oauth/drive/start")
def oauth_drive_start() -> Any:
    """Begin the Google OAuth web flow. Requires real credentials; unverified."""
    if not drive.drive_oauth_configured():
        raise HTTPException(status_code=503, detail="لم يتم ضبط إعدادات OAuth لـ Drive")
    state = secrets.token_urlsafe(32)
    response = RedirectResponse(drive.build_authorization_url(state), status_code=302)
    response.set_cookie("workshop_oauth_state", state, httponly=True, samesite="lax", max_age=600)
    return response


@app.get("/oauth/drive/callback")
def oauth_drive_callback(request: Request, code: str | None = None, error: str | None = None,
                         state: str | None = None) -> Any:
    """OAuth redirect target: exchanges the code and stores the token server-side."""
    if error:
        return RedirectResponse("/?drive=denied")
    cookie_state = request.cookies.get("workshop_oauth_state")
    if not code or not state or not cookie_state or not secrets.compare_digest(state, cookie_state):
        raise HTTPException(status_code=400, detail="حالة OAuth غير صالحة")
    drive.exchange_code_for_credentials(code)
    response = RedirectResponse("/?drive=connected")
    response.delete_cookie("workshop_oauth_state")
    return response


@app.get("/oauth/drive/status")
def oauth_drive_status() -> dict[str, bool]:
    return {
        "configured": drive.drive_oauth_configured(),
        "authorized": drive.drive_token_present(),
    }


def mount_frontend(target_app: FastAPI | None = None, dist: Path | None = None) -> bool:
    """Serve the built React frontend from this service when frontend/dist
    exists (prebuilt and committed — no Node.js/npm required at runtime).
    Registered after the API routes, so /api and /oauth always take
    precedence. The "APP PY FILE" entry point cannot run Vite itself; the
    build must exist on disk before startup."""
    from fastapi.staticfiles import StaticFiles

    default_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    dist = dist or Path(os.getenv("FRONTEND_DIST", str(default_dist)))
    if dist.is_dir() and (dist / "index.html").is_file():
        (target_app or app).mount(
            "/", StaticFiles(directory=str(dist), html=True), name="frontend"
        )
        return True
    return False


# ---------- workspace: project memory ----------


@app.get("/api/memory")
def list_project_memory(session: Session = Depends(get_session)) -> Any:
    from . import memory as memory_service

    return [memory_service.serialize(item)
            for item in memory_service.list_memory(session)]


class MemoryBody(BaseModel):
    key: str = Field(min_length=1, max_length=255)
    value: str = Field(min_length=1, max_length=500)
    category: str = Field(default="project", max_length=30)
    enabled: bool = True


@app.post("/api/memory", status_code=201)
def add_project_memory(payload: MemoryBody, session: Session = Depends(get_session)) -> Any:
    from . import memory as memory_service

    try:
        item = memory_service.add_memory(
            session, payload.key, payload.value,
            category=payload.category, enabled=payload.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    session.commit()
    return memory_service.serialize(item)


class MemoryPatch(BaseModel):
    key: str | None = Field(default=None, max_length=255)
    value: str | None = Field(default=None, max_length=500)
    category: str | None = Field(default=None, max_length=30)
    enabled: bool | None = None
    confidence: str | None = Field(default=None, max_length=20)


@app.patch("/api/memory/{memory_id}")
def patch_project_memory(memory_id: str, payload: MemoryPatch,
                         session: Session = Depends(get_session)) -> Any:
    from . import memory as memory_service

    try:
        item = memory_service.update_memory(
            session, memory_id, key=payload.key, value=payload.value,
            category=payload.category, enabled=payload.enabled,
            confidence=payload.confidence,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="عنصر الذاكرة غير موجود")
    session.commit()
    return memory_service.serialize(item)


@app.delete("/api/memory/{memory_id}", status_code=204)
def delete_project_memory(memory_id: str, session: Session = Depends(get_session)) -> None:
    from . import memory as memory_service

    if not memory_service.delete_memory(session, memory_id):
        raise HTTPException(status_code=404, detail="عنصر الذاكرة غير موجود")
    session.commit()


# ---------- workspace: plans ----------


@app.get("/api/plans/{plan_id}")
def get_plan(plan_id: str, session: Session = Depends(get_session)) -> Any:
    from . import plans as plan_service

    plan = plan_service.get_plan(session, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="الخطة غير موجودة")
    return plan_service.serialize(plan)


@app.post("/api/plans/{plan_id}/approve")
def approve_plan(plan_id: str, session: Session = Depends(get_session)) -> Any:
    from . import plans as plan_service

    plan = plan_service.approve_plan(session, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="الخطة غير موجودة")
    if plan.status == "approved":
        task = session.get(Task, plan.task_id) if plan.task_id else None
        if task is not None and not plan.approvals_created:
            plan_service.create_step_approvals(session, plan, task_id=task.id)
            plan.approvals_created = True
    session.commit()
    serialized = plan_service.serialize(plan)
    if plan.task_id:
        task = session.get(Task, plan.task_id)
        serialized["task"] = task_to_dict(task) if task else None
    return serialized


@app.post("/api/plans/{plan_id}/reject")
def reject_plan(plan_id: str, session: Session = Depends(get_session)) -> Any:
    from . import plans as plan_service

    plan = plan_service.reject_plan(session, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="الخطة غير موجودة")
    session.commit()
    return plan_service.serialize(plan)


@app.post("/api/plans/{plan_id}/cancel")
def cancel_plan(plan_id: str, session: Session = Depends(get_session)) -> Any:
    from . import plans as plan_service

    plan = plan_service.cancel_plan(session, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="الخطة غير موجودة")
    if plan.task_id:
        task = session.get(Task, plan.task_id)
        if task is not None and task.status in ("queued", "sandbox_wait"):
            task_service.cancel_task(session, plan.task_id)
    session.commit()
    return plan_service.serialize(plan)


class PlanEditBody(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    steps: list[dict[str, Any]] = Field(default_factory=list, max_length=20)


@app.post("/api/plans/{plan_id}/edit")
def edit_plan(plan_id: str, payload: PlanEditBody,
              session: Session = Depends(get_session)) -> Any:
    from . import plans as plan_service

    try:
        plan = plan_service.edit_plan(session, plan_id, payload.steps,
                                      title=payload.title)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if plan is None:
        raise HTTPException(status_code=404, detail="الخطة غير موجودة")
    session.commit()
    return plan_service.serialize(plan)


# ---------- workspace: approvals ----------


@app.get("/api/approvals/{approval_id}")
def get_approval(approval_id: str, session: Session = Depends(get_session)) -> Any:
    from . import approvals as approval_service

    approval = approval_service.get_approval(session, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="طلب الموافقة غير موجود")
    return approval_service.serialize(approval)


@app.post("/api/approvals/{approval_id}/approve")
def approve_operation(approval_id: str, session: Session = Depends(get_session)) -> Any:
    from . import approvals as approval_service

    approval = approval_service.approve(session, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="طلب الموافقة غير موجود")
    session.commit()
    return approval_service.serialize(approval)


@app.post("/api/approvals/{approval_id}/reject")
def reject_operation(approval_id: str, session: Session = Depends(get_session)) -> Any:
    from . import approvals as approval_service

    approval = approval_service.reject(session, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="طلب الموافقة غير موجود")
    session.commit()
    return approval_service.serialize(approval)


@app.post("/api/approvals/{approval_id}/cancel")
def cancel_operation(approval_id: str, session: Session = Depends(get_session)) -> Any:
    from . import approvals as approval_service

    approval = approval_service.cancel(session, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="طلب الموافقة غير موجود")
    session.commit()
    return approval_service.serialize(approval)


# ---------- workspace: diffs ----------


@app.get("/api/tasks/{task_id}/diff")
def task_diffs(task_id: str, session: Session = Depends(get_session)) -> Any:
    from . import diffs as diff_service
    from .models import ChangeDiff

    records = session.scalars(
        select(ChangeDiff).where(ChangeDiff.task_id == task_id)
        .order_by(ChangeDiff.created_at.desc())
    ).all()
    return [diff_service.serialize(record) for record in records]


@app.get("/api/diffs/{diff_id}")
def get_diff(diff_id: str, session: Session = Depends(get_session)) -> Any:
    from . import diffs as diff_service
    from .models import ChangeDiff

    record = session.get(ChangeDiff, diff_id)
    if record is None:
        raise HTTPException(status_code=404, detail="سجل التغييرات غير موجود")
    return diff_service.serialize(record)


@app.post("/api/diffs/{diff_id}/approve")
def approve_diff(diff_id: str, session: Session = Depends(get_session)) -> Any:
    from . import diffs as diff_service

    record = diff_service.review(session, diff_id, "approve")
    if record is None:
        raise HTTPException(status_code=404, detail="سجل التغييرات غير موجود")
    session.commit()
    return diff_service.serialize(record)


@app.post("/api/diffs/{diff_id}/apply")
def apply_diff(diff_id: str, session: Session = Depends(get_session)) -> Any:
    from . import diffs as diff_service

    record = diff_service.review(session, diff_id, "apply")
    if record is None:
        raise HTTPException(status_code=404, detail="سجل التغييرات غير موجود")
    session.commit()
    return diff_service.serialize(record)


@app.post("/api/diffs/{diff_id}/reject")
def reject_diff(diff_id: str, session: Session = Depends(get_session)) -> Any:
    from . import diffs as diff_service

    record = diff_service.review(session, diff_id, "reject")
    if record is None:
        raise HTTPException(status_code=404, detail="سجل التغييرات غير موجود")
    session.commit()
    return diff_service.serialize(record)


@app.delete("/api/diffs/{diff_id}", status_code=204)
def delete_diff(diff_id: str, session: Session = Depends(get_session)) -> None:
    from . import diffs as diff_service

    if not diff_service.delete_diff(session, diff_id):
        raise HTTPException(status_code=404, detail="سجل التغييرات غير موجود")
    session.commit()


# ---------- workspace: recovery ----------


@app.get("/api/tasks/{task_id}/recovery")
def task_recovery(task_id: str, session: Session = Depends(get_session)) -> Any:
    from . import recovery as recovery_service

    state = recovery_service.status(session, task_id)
    if state is None:
        raise HTTPException(status_code=404, detail="المهمة غير موجودة")
    return state


class RecoveryBody(BaseModel):
    request_id: str | None = Field(default=None, max_length=80)
    approval_id: str | None = Field(default=None, max_length=36)


@app.post("/api/tasks/{task_id}/resume")
def resume_task(task_id: str, payload: RecoveryBody | None = None,
                session: Session = Depends(get_session)) -> Any:
    """Resume an interrupted sandbox execution. A fresh approval is required
    for each resume that would run real work again; the request_id makes the
    call idempotent so a retry cannot launch a duplicate execution."""
    from . import approvals as approval_service
    from . import recovery as recovery_service

    body = payload or RecoveryBody()
    task = session.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="المهمة غير موجودة")
    if not task.sandbox:
        raise HTTPException(status_code=422, detail="هذه المهمة ليست مهمة بيئة تنفيذ")
    try:
        if body.approval_id:
            approval = approval_service.consume(session, body.approval_id, task_id=task_id)
            if approval is None:
                raise HTTPException(
                    status_code=409,
                    detail="الموافقة غير صالحة أو مستخدمة أو منتهية؛ أنشئ موافقة جديدة",
                )
        else:
            approval = approval_service.create_approval(
                session, operation="resume_execution",
                summary="استئناف تنفيذ متوقف في بيئة التنفيذ",
                task_id=task_id, risk="medium",
            )
            session.commit()
            return {"approval_required": True,
                    "approval": approval_service.serialize(approval)}
        outcome = recovery_service.resume(session, task_id, request_id=body.request_id,
                                          mode="resume")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    session.commit()
    task = session.get(Task, task_id)
    return {**outcome, "task": task_to_dict(task) if task else None}


# ---------- workspace: tools registry ----------


@app.get("/api/tools")
def tools_registry(refresh: bool = False, session: Session = Depends(get_session)) -> Any:
    from . import tools as tools_service

    return tools_service.registry(session, refresh=refresh)


# ---------- media: provider jobs and artifacts ----------
# Media generation lives entirely outside the AI routing and sandbox paths.
# Every endpoint takes the owning conversation_id and refuses access from a
# different conversation. No credentials, no filesystem paths, no raw
# provider payloads ever appear in responses.


def _owned_media_job(session: Session, media_job_id: str, conversation_id: str):
    from .media import jobs as media_jobs

    job = media_jobs.get_media_job(session, media_job_id)
    if job is None or job.conversation_id != conversation_id:
        raise HTTPException(status_code=404, detail="مهمة الوسائط غير موجودة")
    return job


def _owned_artifact(session: Session, artifact_id: str, conversation_id: str):
    from .media import artifacts as artifact_store

    artifact = artifact_store.get_media_artifact(session, artifact_id)
    if artifact is None or artifact.conversation_id != conversation_id:
        raise HTTPException(status_code=404, detail="ملف الوسائط غير موجود")
    return artifact


@app.get("/api/media-jobs/{media_job_id}")
def get_media_job(media_job_id: str, conversation_id: str,
                  session: Session = Depends(get_session)) -> Any:
    from .media import jobs as media_jobs

    job = _owned_media_job(session, media_job_id, conversation_id)
    return media_jobs.serialize_media_job(job)


@app.get("/api/media-jobs/{media_job_id}/result")
def get_media_job_result(media_job_id: str, conversation_id: str,
                         session: Session = Depends(get_session)) -> Any:
    from .media import artifacts as artifact_store
    from .media import jobs as media_jobs

    job = _owned_media_job(session, media_job_id, conversation_id)
    body = media_jobs.serialize_media_job(job)
    if job.output_artifact_id:
        artifact = artifact_store.get_media_artifact(session, job.output_artifact_id)
        if artifact is not None:
            body["artifact"] = artifact_store.serialize_media_artifact(artifact)
    return body


@app.post("/api/media-jobs/{media_job_id}/cancel")
def cancel_media_job(media_job_id: str, conversation_id: str,
                     session: Session = Depends(get_session)) -> Any:
    import asyncio

    from .media import jobs as media_jobs
    from .media.video import cancel_media_job as cancel_service

    job = _owned_media_job(session, media_job_id, conversation_id)
    cancel_service(session, job.id, conversation_id=conversation_id)
    session.commit()
    session.refresh(job)
    return media_jobs.serialize_media_job(job)


@app.post("/api/media-jobs/{media_job_id}/retry")
def retry_media_job(media_job_id: str, conversation_id: str,
                    session: Session = Depends(get_session)) -> Any:
    import asyncio

    from .media import jobs as media_jobs
    from .media import service as media_service

    job = _owned_media_job(session, media_job_id, conversation_id)
    if job.status not in ("failed", "cancelled", "expired", "resumable"):
        raise HTTPException(status_code=409, detail="لا يمكن إعادة محاولة مهمة نشطة أو مكتملة")
    try:
        asyncio.run(media_service.retry_media_job(session, job))
    except Exception:
        session.rollback()
        raise HTTPException(status_code=502, detail="تعذرت إعادة المحاولة لدى مزوّد الوسائط")
    session.commit()
    session.refresh(job)
    return media_jobs.serialize_media_job(job)


class MediaCreateBody(BaseModel):
    """Creation request for the media endpoints. MIME types and file metadata
    from the client are never trusted; the server derives them."""
    media_type: str = Field(min_length=1, max_length=12)
    operation: str = Field(min_length=1, max_length=24)
    prompt: str = Field(default="", max_length=8000)
    negative_prompt: str | None = Field(default=None, max_length=8000)
    input_artifact_id: str | None = Field(default=None, max_length=36)
    reference_artifact_ids: list[str] = Field(default_factory=list, max_length=8)
    provider: str = Field(default="auto", max_length=64)
    model: str | None = Field(default=None, max_length=200)
    aspect_ratio: str | None = Field(default="16:9", max_length=12)
    width: int | None = Field(default=None, ge=0, le=100000)
    height: int | None = Field(default=None, ge=0, le=100000)
    duration_seconds: float | None = Field(default=None, ge=0)
    audio: bool | None = None
    output_format: str = Field(default="png", max_length=12)
    idempotency_key: str | None = Field(default=None, max_length=80)


def _media_http_error(exc: "Exception") -> HTTPException:
    """Map internal media errors to safe HTTP codes (no provider details)."""
    from .media import errors as me

    if isinstance(exc, (me.UnsupportedMediaTypeError, me.InvalidMediaRequestError,
                        me.InvalidDimensionsError, me.InvalidDurationError,
                        me.UnsupportedFormatError, me.InvalidProviderModelError)):
        return HTTPException(status_code=422, detail=str(exc) or exc.default_message)
    if isinstance(exc, (me.MissingArtifactError, me.UnauthorizedArtifactError)):
        return HTTPException(status_code=404, detail=exc.default_message)
    if isinstance(exc, me.UnavailableProviderError):
        return HTTPException(status_code=503, detail=str(exc) or exc.default_message)
    if isinstance(exc, me.MediaPermanentError):
        return HTTPException(status_code=502, detail=exc.default_message)
    if isinstance(exc, me.MediaTemporaryError):
        return HTTPException(status_code=503, detail=exc.default_message)
    return HTTPException(status_code=502, detail="فشل طلب الوسائط")


@app.post("/api/conversations/{conversation_id}/media", status_code=201)
def create_media_request(conversation_id: str, payload: MediaCreateBody,
                         session: Session = Depends(get_session)) -> Any:
    """Create an image or video generation job inside a conversation.

    Image requests complete synchronously with the artifact attached when the
    provider finishes quickly; video requests return the async MediaJob for
    polling. Duplicate idempotency keys return the original job.
    """
    import asyncio

    from .conversations import get_conversation as get_conversation_model
    from .media import errors as me
    from .media import jobs as media_jobs
    from .media import service as media_service
    from .media import video as video_service
    from .media.models import MediaRequest

    thread = get_conversation_model(session, conversation_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="المحادثة غير موجودة")
    request = MediaRequest(
        media_type=payload.media_type, operation=payload.operation,
        prompt=payload.prompt, negative_prompt=payload.negative_prompt,
        input_artifact_id=payload.input_artifact_id,
        reference_artifact_ids=payload.reference_artifact_ids,
        provider=payload.provider, model=payload.model,
        aspect_ratio=payload.aspect_ratio, width=payload.width,
        height=payload.height, duration_seconds=payload.duration_seconds,
        audio=payload.audio, output_format=payload.output_format,
    )
    try:
        if payload.media_type == "video":
            job, created = asyncio.run(video_service.create_video_job(
                session, request, conversation_id=conversation_id,
                idempotency_key=payload.idempotency_key))
        else:
            job, created = asyncio.run(media_service.create_image_job(
                session, request, conversation_id=conversation_id,
                idempotency_key=payload.idempotency_key))
    except me.MediaError as exc:
        raise _media_http_error(exc) from exc
    if created and job.status == "failed" \
            and job.error_code == "provider_unavailable":
        raise HTTPException(status_code=503,
                            detail=job.error_message or "لا يوجد مزوّد وسائط متوفر")
    session.commit()
    session.refresh(job)
    body = media_jobs.serialize_media_job(job)
    if job.output_artifact_id:
        from .media import artifacts as artifact_store

        artifact = artifact_store.get_media_artifact(session, job.output_artifact_id)
        if artifact is not None:
            body["artifact"] = artifact_store.serialize_media_artifact(artifact)
    return body


@app.get("/api/artifacts/{artifact_id}")
def get_media_artifact(artifact_id: str, conversation_id: str,
                       session: Session = Depends(get_session)) -> Any:
    from .media import artifacts as artifact_store

    artifact = _owned_artifact(session, artifact_id, conversation_id)
    return artifact_store.serialize_media_artifact(artifact)


@app.get("/api/artifacts/{artifact_id}/download")
def download_media_artifact(artifact_id: str, conversation_id: str,
                            session: Session = Depends(get_session)) -> Response:
    from .media import artifacts as artifact_store

    artifact = _owned_artifact(session, artifact_id, conversation_id)
    data = artifact_store.read_artifact_bytes(artifact)
    if data is None:
        raise HTTPException(status_code=404, detail="ملف الوسائط غير موجود في التخزين")
    quoted = urllib.parse.quote(artifact.filename)
    return Response(
        content=data,
        media_type=artifact.mime_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )


mount_frontend()
