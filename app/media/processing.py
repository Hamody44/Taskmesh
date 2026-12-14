"""Deterministic media processing through the existing sandbox bridge.

FFmpeg-style operations (convert, trim, concat, subtitles, audio mix,
thumbnail, frame extraction) run as server-generated scripts on the remote
sandbox worker — never as raw user commands. Every argument is produced
here from validated numbers/enums; user text never reaches a command line.
Blender/Godot rendering keeps using the existing model-driven sandbox path.
"""
from __future__ import annotations

import base64
import uuid
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import MediaArtifact, MediaJob, SandboxJob, Task
from . import artifacts as artifact_store
from . import jobs as job_store
from .errors import (
    InvalidMediaRequestError,
    MissingArtifactError,
    UnauthorizedArtifactError,
)
from .errors import MediaPermanentError
from .service import _inspect_image

# Fine-grained processing intents → normalized operation.
OPERATION_FOR_INTENT: dict[str, str] = {
    "video_trim": "trim",
    "video_concat": "concat",
    "video_subtitle": "subtitle",
    "video_audio_mix": "audio_mix",
    "media_convert": "convert",
    "media_thumbnail": "thumbnail",
    "media_frame_extract": "frame_extract",
}

# (min, max) inputs per operation; subtitle/audio-mix secondary input is an
# artifact too (never pasted text).
_INPUT_COUNTS: dict[str, tuple[int, int]] = {
    "trim": (1, 1),
    "concat": (2, 8),
    "subtitle": (2, 2),
    "audio_mix": (2, 2),
    "convert": (1, 1),
    "thumbnail": (1, 1),
    "frame_extract": (1, 1),
}

_MAX_NUMERIC = 24 * 3600
_ALLOWED_PARAM_KEYS = {"start", "end", "at", "fps", "scale", "target_format", "crf"}


@dataclass
class ProcessingPlan:
    operation: str
    media_type: str
    inputs: list[tuple[str, str]] = field(default_factory=list)  # (artifact_id, internal_name)
    output_name: str = "output"
    argv: list[str] = field(default_factory=list)
    params: dict = field(default_factory=dict)


def _number(params: dict, key: str, *, low: float, high: float) -> float | None:
    raw = params.get(key)
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise InvalidMediaRequestError(f"قيمة {key} يجب أن تكون رقماً") from exc
    if value != value or value in (float("inf"), float("-inf")):
        raise InvalidMediaRequestError(f"قيمة {key} غير صالحة")
    return max(low, min(high, value))


def _artifact_for(session: Session, artifact_id: str, conversation_id: str,
                  position: int) -> MediaArtifact:
    if not artifact_id:
        raise MissingArtifactError()
    artifact = artifact_store.get_media_artifact(session, artifact_id)
    if artifact is None:
        raise MissingArtifactError()
    if artifact.conversation_id != conversation_id:
        raise UnauthorizedArtifactError()
    ext = artifact_store.EXT_FOR_MIME.get(artifact.mime_type)
    if not ext:
        raise InvalidMediaRequestError("نوع ملف الإدخال غير مدعوم للمعالجة")
    _ = position
    return artifact


def build_processing_plan(session: Session, *, intent: str, conversation_id: str,
                          artifact_ids: list[str], params: dict | None = None,
                          settings: Settings | None = None) -> ProcessingPlan:
    settings = settings or get_settings()
    operation = OPERATION_FOR_INTENT.get(intent)
    if operation is None:
        raise InvalidMediaRequestError("عملية معالجة غير معروفة")
    params = {k: v for k, v in (params or {}).items() if k in _ALLOWED_PARAM_KEYS}
    counts = _INPUT_COUNTS[operation]
    if not counts[0] <= len(artifact_ids) <= counts[1]:
        raise InvalidMediaRequestError("عدد ملفات الإدخال غير مناسب لهذه العملية")
    artifacts = [_artifact_for(session, artifact_id, conversation_id, i)
                 for i, artifact_id in enumerate(artifact_ids)]
    inputs = [(artifact.id,
               f"input_{i}.{artifact_store.EXT_FOR_MIME[artifact.mime_type]}")
              for i, artifact in enumerate(artifacts)]

    if operation == "trim":
        start = _number(params, "start", low=0, high=_MAX_NUMERIC)
        end = _number(params, "end", low=0, high=_MAX_NUMERIC)
        if start is None or end is None or end <= start:
            raise InvalidMediaRequestError("حدود القص غير صالحة")
        argv = ["ffmpeg", "-y", "-i", inputs[0][1],
                "-ss", repr(start), "-to", repr(end), "-c", "copy",
                "output.mp4"]
        return ProcessingPlan(operation, "video", inputs, "output.mp4", argv, params)
    if operation == "convert":
        target = params.get("target_format")
        if target not in ("mp4", "webm", "mov", "png", "jpg", "webp", "mp3", "wav", "ogg"):
            raise InvalidMediaRequestError("صيغة التحويل غير مدعومة")
        media_type = "image" if target in ("png", "jpg", "webp") else \
            "audio" if target in ("mp3", "wav", "ogg") else "video"
        crf = _number(params, "crf", low=0, high=51) if "crf" in params else None
        argv = ["ffmpeg", "-y", "-i", inputs[0][1]]
        if crf is not None and media_type == "video":
            argv += ["-crf", repr(crf)]
        argv.append(f"output.{target}")
        return ProcessingPlan(operation, media_type, inputs, f"output.{target}", argv, params)
    if operation == "concat":
        argv = ["ffmpeg", "-y"]
        for _, name in inputs:
            argv += ["-i", name]
        argv += ["-filter_complex",
                 "".join(f"[{i}:v]" for i in range(len(inputs))) + "concat=n="
                 + str(len(inputs)) + ":v=1[outv]", "-map", "[outv]", "output.mp4"]
        return ProcessingPlan(operation, "video", inputs, "output.mp4", argv, params)
    if operation == "subtitle":
        argv = ["ffmpeg", "-y", "-i", inputs[0][1],
                "-vf", f"subtitles={inputs[1][1]}", "output.mp4"]
        return ProcessingPlan(operation, "video", inputs, "output.mp4", argv, params)
    if operation == "audio_mix":
        argv = ["ffmpeg", "-y", "-i", inputs[0][1], "-i", inputs[1][1],
                "-filter_complex", "[0:a][1:a]amix=inputs=2[a]",
                "-map", "0:v", "-map", "[a]", "-c:v", "copy", "output.mp4"]
        return ProcessingPlan(operation, "video", inputs, "output.mp4", argv, params)
    if operation == "thumbnail":
        at = _number(params, "at", low=0, high=_MAX_NUMERIC) or 0.0
        argv = ["ffmpeg", "-y", "-ss", repr(at), "-i", inputs[0][1],
                "-frames:v", "1", "output.png"]
        return ProcessingPlan(operation, "image", inputs, "output.png", argv, params)
    if operation == "frame_extract":
        fps = _number(params, "fps", low=0.01, high=60) or 1.0
        argv = ["ffmpeg", "-y", "-i", inputs[0][1], "-vf", f"fps={repr(fps)}",
                "frame_%04d.png"]
        return ProcessingPlan(operation, "image", inputs, "frame_%04d.png", argv, params)
    raise InvalidMediaRequestError("عملية معالجة غير معروفة")


def render_script(plan: ProcessingPlan, *, timeout_seconds: int) -> str:
    """Deterministic bash script. Every token is server-generated; there is
    no interpolation of user-provided text anywhere in the script."""
    quoted = " ".join("'" + arg.replace("'", "'\\''") + "'" for arg in plan.argv)
    lines = [
        "#!/bin/bash",
        "set -euo pipefail",
        f"timeout {int(timeout_seconds)} " + quoted,
    ]
    return "\n".join(lines) + "\n"


def create_media_processing_job(session: Session, *, conversation_id: str,
                                message_id: str | None, intent: str,
                                artifact_ids: list[str], params: dict | None = None,
                                idempotency_key: str | None = None,
                                settings: Settings | None = None) -> tuple[MediaJob, bool]:
    """Validate, build the deterministic plan, and queue a sandbox job."""
    settings = settings or get_settings()
    existing = job_store.find_by_idempotency_key(session, idempotency_key or "")
    if existing is not None:
        return existing, False
    plan = build_processing_plan(session, intent=intent, conversation_id=conversation_id,
                                 artifact_ids=artifact_ids, params=params,
                                 settings=settings)
    script = render_script(plan,
                           timeout_seconds=settings.sandbox_run_timeout_seconds)
    import time as _time

    task = Task(
        id=str(uuid.uuid4()), prompt=f"[media processing] {intent}",
        status="processing", sandbox=True, conversation_id=conversation_id,
        created_at=_time.time(),
    )
    session.add(task)
    session.flush()
    job = MediaJob(
        id=str(uuid.uuid4()), conversation_id=conversation_id,
        message_id=message_id, task_id=task.id,
        media_type=plan.media_type, operation="convert_and_edit",
        status="post_processing", prompt=intent,
        input_artifact_id=plan.inputs[0][0] if plan.inputs else None,
        output_format=plan.output_name.rsplit(".", 1)[-1]
        if "." in plan.output_name else None,
        idempotency_key=idempotency_key or None,
        created_at=_time.time(),
    )
    session.add(job)
    sandbox_job = SandboxJob(
        id=str(uuid.uuid4()), task_id=task.id, script=script, status="queued",
        created_at=_time.time(),
        media_artifact_ids=[artifact_id for artifact_id, _ in plan.inputs],
    )
    session.add(sandbox_job)
    session.flush()
    job.task_id = task.id
    return job, True


def validate_output_file(filename: str, data: bytes, *,
                         media_type: str,
                         settings: Settings | None = None) -> bool:
    settings = settings or get_settings()
    if not data or len(data) > settings.media_max_output_bytes:
        return False
    lower = filename.lower()
    if media_type == "image" or lower.endswith((".png", ".jpg", ".jpeg", ".webp")):
        fmt, _, _ = _inspect_image(data)
        return fmt is not None
    if lower.endswith(".mp4"):
        return len(data) > 12 and data[4:8] == b"ftyp"
    if lower.endswith(".webm"):
        return data.startswith(b"\x1a\x45\xdf\xa3")
    return True


def finalize_processing_result(session: Session, task_id: str,
                               files: list[tuple[str, bytes]], *,
                               settings: Settings | None = None) -> MediaJob | None:
    """Called after sandbox output files are stored: validate them, create
    the output artifact, and complete the tracking MediaJob. Never overwrites
    the input artifact — a separate artifact is always created."""
    settings = settings or get_settings()
    from sqlalchemy import select as _select

    job = session.scalars(
        _select(MediaJob).where(MediaJob.task_id == task_id,
                                MediaJob.status == "post_processing")
    ).first()
    if job is None:
        return None
    valid = [(name, data) for name, data in files
             if validate_output_file(name, data, media_type=job.media_type,
                                     settings=settings)]
    if not valid:
        job_store.mark_failed(job, error_code="invalid_output",
                              error_message="ناتج المعالجة غير صالح")
        return job
    name, data = valid[0]
    mime = _mime_for_name(name, job.media_type)
    artifact = artifact_store.save_media_artifact(
        session, data=data, mime_type=mime, media_type=job.media_type,
        conversation_id=job.conversation_id, message_id=job.message_id,
        media_job_id=job.id, provider="sandbox",
        provider_metadata={"operation": job.prompt, "source": "sandbox_processing"},
        settings=settings,
    )
    return job_store.mark_completed(job, output_artifact_id=artifact.id)


def _mime_for_name(filename: str, media_type: str) -> str:
    lower = filename.lower()
    for mime, ext in artifact_store.EXT_FOR_MIME.items():
        if lower.endswith("." + ext):
            return mime
    return "video/mp4" if media_type == "video" else "application/octet-stream"


def claim_input_files(session: Session, media_artifact_ids: list[str], *,
                      settings: Settings | None = None) -> list[dict]:
    """Base64 input files for a claimed sandbox job (bridge uploads them to
    the worker workdir). Sizes are guarded; missing files are skipped."""
    settings = settings or get_settings()
    files: list[dict] = []
    for index, artifact_id in enumerate(media_artifact_ids[: settings.sandbox_max_files]):
        artifact = artifact_store.get_media_artifact(session, artifact_id)
        if artifact is None:
            continue
        data = artifact_store.read_artifact_bytes(artifact, settings)
        if data is None or len(data) > settings.media_max_output_bytes:
            continue
        ext = artifact_store.EXT_FOR_MIME.get(artifact.mime_type, "bin")
        files.append({
            "filename": f"input_{index}.{ext}",
            "content_b64": base64.b64encode(data).decode("ascii"),
        })
    return files
