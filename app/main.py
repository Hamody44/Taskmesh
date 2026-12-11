"""FastAPI web application for workshop.

Endpoints create, list, and view AI tasks, upload task artifacts to Google
Drive, and drive the OAuth web authorization flow. The worker is a separate
process and does all model execution and Drive saving.
"""
from __future__ import annotations

import os
import secrets
import sys
import tempfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import drive, tasks as task_service
from .allowlist import configured_model_problems
from .config import get_settings
from .db import get_session, init_db
from .models import Task


def _iso(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def task_to_dict(task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "prompt": task.prompt,
        "status": task.status,
        "executor": task.executor,
        "recommended_executor": task.recommended_executor,
        "recommended_model": task.recommended_model,
        "result": task.result,
        "error": task.error,
        "created_at": _iso(task.created_at),
        "updated_at": _iso(task.updated_at),
        "started_at": _iso(task.started_at),
        "completed_at": _iso(task.completed_at),
        "attempt_count": task.attempt_count,
        "max_attempts": task.max_attempts,
        "next_attempt_at": _iso(task.next_attempt_at),
        "drive_file_id": task.drive_file_id,
        "drive_link": task.drive_link,
        "drive_status": task.drive_status,
        "drive_error": task.drive_error,
        "drive_artifacts": list(task.drive_artifacts or []),
    }


class TaskCreate(BaseModel):
    prompt: str = Field(min_length=1, max_length=get_settings().max_prompt_chars)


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
    discord_task = None
    if settings.enable_discord_bot:
        from .discord_bot import start_discord_bot, stop_discord_bot

        discord_task = await start_discord_bot(settings)
    try:
        yield
    finally:
        if discord_task is not None:
            from .discord_bot import stop_discord_bot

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


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "app": "workshop"}


@app.post("/api/tasks", status_code=201, response_model=TaskOut)
def create_new_task(payload: TaskCreate, session: Session = Depends(get_session)) -> Any:
    prompt = payload.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=422, detail="نص المهمة مطلوب")
    task = task_service.create_task(session, prompt)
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
        raise HTTPException(status_code=503, detail="لم يتم ضبط إعدادات OAuth لجوجل درايف")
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


mount_frontend()
