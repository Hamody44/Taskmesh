"""Media artifact storage: controlled filenames on disk, metadata in DB.

Binary media data never enters the database. Filenames are generated
server-side (artifact id + extension) — untrusted input never reaches a
storage path. storage_path is server-side only and never serialized.
"""
from __future__ import annotations

import hashlib
import time
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import MediaArtifact
from .errors import InvalidMediaRequestError
from .providers.base import safe_metadata

# mime_type -> file extension (server-controlled; client hints are ignored)
EXT_FOR_MIME: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "video/mp4": "mp4",
    "video/webm": "webm",
    "video/quicktime": "mov",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/ogg": "ogg",
}


def _storage_dir(settings: Settings) -> Path:
    path = Path(settings.media_storage_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_media_artifact(session: Session, artifact_id: str) -> MediaArtifact | None:
    return session.get(MediaArtifact, artifact_id)


def find_artifact_for_job(session: Session, media_job_id: str) -> MediaArtifact | None:
    if not media_job_id:
        return None
    return session.scalars(
        select(MediaArtifact).where(MediaArtifact.media_job_id == media_job_id)
    ).first()


def artifact_owner(session: Session, artifact_id: str) -> str | None:
    """Owning conversation id for an artifact, or None when unknown."""
    artifact = get_media_artifact(session, artifact_id)
    return artifact.conversation_id if artifact else None


def artifact_path(artifact: MediaArtifact, settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    return Path(settings.media_storage_dir) / Path(artifact.storage_path).name


def read_artifact_bytes(artifact: MediaArtifact,
                        settings: Settings | None = None) -> bytes | None:
    path = artifact_path(artifact, settings)
    if not path.is_file():
        return None
    return path.read_bytes()


def save_media_artifact(session: Session, *, data: bytes, mime_type: str,
                        media_type: str, conversation_id: str | None = None,
                        message_id: str | None = None,
                        media_job_id: str | None = None,
                        width: int | None = None, height: int | None = None,
                        duration_seconds: float | None = None,
                        provider: str | None = None,
                        provider_metadata: dict | None = None,
                        settings: Settings | None = None) -> MediaArtifact:
    settings = settings or get_settings()
    if not data:
        raise InvalidMediaRequestError("ملف الوسائط فارغ")
    if len(data) > settings.media_max_output_bytes:
        raise InvalidMediaRequestError("حجم ملف الوسائط يتجاوز الحد المسموح")
    existing = find_artifact_for_job(session, media_job_id or "")
    if existing is not None:
        return existing
    ext = EXT_FOR_MIME.get(mime_type)
    if not ext:
        raise InvalidMediaRequestError("نوع MIME غير مدعوم للتخزين")
    artifact_id = str(uuid.uuid4())
    filename = f"{artifact_id}.{ext}"
    path = _storage_dir(settings) / filename
    path.write_bytes(data)
    artifact = MediaArtifact(
        id=artifact_id,
        conversation_id=conversation_id,
        message_id=message_id,
        media_job_id=media_job_id,
        filename=filename,
        mime_type=mime_type,
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        storage_path=filename,
        media_type=media_type,
        width=width,
        height=height,
        duration_seconds=duration_seconds,
        provider=provider,
        provider_metadata=safe_metadata(provider_metadata),
        created_at=time.time(),
    )
    session.add(artifact)
    session.flush()
    return artifact
