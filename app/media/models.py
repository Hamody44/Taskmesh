"""Validated data contracts for media requests and results.

Pure dataclasses plus explicit validation functions (project convention:
Pydantic only at the API boundary, dataclasses + Arabic-message validation
inside modules). No secrets and no large payloads may enter metadata.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from ..memory import contains_secret
from .errors import (
    InvalidDimensionsError,
    InvalidDurationError,
    InvalidMediaRequestError,
    InvalidProviderModelError,
    MissingArtifactError,
    UnsupportedFormatError,
    UnsupportedMediaTypeError,
    UnauthorizedArtifactError,
)

MEDIA_TYPES = ("image", "video", "audio")

# Operations allowed per media type. generate/edit belong to the Media
# Provider layer; convert/convert_and_edit belong to sandbox processing and
# only appear in contracts so routing can express them.
MEDIA_OPERATIONS: dict[str, tuple[str, ...]] = {
    "image": ("generate", "edit", "convert"),
    "video": ("generate", "edit", "convert", "convert_and_edit"),
    "audio": ("generate", "convert"),
}

ASPECT_RATIOS = ("1:1", "4:3", "3:4", "16:9", "9:16", "3:2", "2:3", "21:9")

MIN_DIMENSION = 64
MAX_DIMENSION = 4096
MAX_DURATION_SECONDS = 600
MAX_PROMPT_CHARS = 8000
MAX_METADATA_BYTES = 8192
MAX_METADATA_KEY_CHARS = 100
MAX_MODEL_CHARS = 200

OUTPUT_FORMATS: dict[str, tuple[str, ...]] = {
    "image": ("png", "jpg", "jpeg", "webp"),
    "video": ("mp4", "webm", "mov"),
    "audio": ("mp3", "wav", "ogg"),
}

MIME_FOR_FORMAT: dict[str, str] = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "mp4": "video/mp4",
    "webm": "video/webm",
    "mov": "video/quicktime",
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "ogg": "audio/ogg",
}

MEDIA_JOB_STATUSES = (
    "created", "queued", "submitted", "processing", "downloading",
    "post_processing", "completed", "failed", "cancelled", "interrupted",
    "resumable", "expired",
)

PROVIDER_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

EXT_FOR_IMAGE_MIME: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
}

# artifact_id -> owning conversation_id (or None when unknown). Provided by
# the caller so contracts stay free of database access.
ArtifactOwnerLookup = Callable[[str], str | None]


def expected_mime(output_format: str) -> str | None:
    return MIME_FOR_FORMAT.get((output_format or "").lower())


def detect_image_mime(data: bytes) -> str | None:
    """Return the real image MIME type from magic bytes, or None.

    Bytes are the source of truth: a declared content type from a provider or
    client is never trusted over what the file actually is.
    """
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def image_extension(mime_type: str) -> str | None:
    ext = EXT_FOR_IMAGE_MIME.get(mime_type)
    return ext


@dataclass
class MediaRequest:
    media_type: str = "image"
    operation: str = "generate"
    prompt: str = ""
    negative_prompt: str | None = None
    input_artifact_id: str | None = None
    reference_artifact_ids: list[str] = field(default_factory=list)
    provider: str = "auto"
    model: str | None = None
    aspect_ratio: str | None = "16:9"
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None
    audio: bool | None = None
    output_format: str = "png"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MediaResult:
    media_type: str = "image"
    operation: str = "generate"
    provider: str = ""
    provider_job_id: str = ""
    status: str = "created"
    artifact_id: str | None = None
    mime_type: str | None = None
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _validate_metadata(metadata: dict[str, Any]) -> None:
    if not isinstance(metadata, dict):
        raise InvalidMediaRequestError("البيانات الإضافية يجب أن تكون كائناً")
    for key in metadata:
        if not isinstance(key, str) or not key or len(key) > MAX_METADATA_KEY_CHARS:
            raise InvalidMediaRequestError("مفتاح غير صالح في البيانات الإضافية")
    try:
        serialized = json.dumps(metadata, ensure_ascii=False, default=str)
    except (TypeError, ValueError) as exc:
        raise InvalidMediaRequestError("البيانات الإضافية غير قابلة للتسلسل") from exc
    if len(serialized.encode("utf-8")) > MAX_METADATA_BYTES:
        raise InvalidMediaRequestError("البيانات الإضافية أكبر من الحد المسموح")
    if contains_secret(serialized):
        raise InvalidMediaRequestError("لا يمكن إرسال أسرار أو مفاتيح في بيانات الوسائط")


def _validate_artifacts(request: MediaRequest, *, conversation_id: str | None,
                        artifact_owner: ArtifactOwnerLookup | None) -> None:
    if artifact_owner is None:
        return
    ids = list(request.reference_artifact_ids)
    if request.input_artifact_id:
        ids.insert(0, request.input_artifact_id)
    for artifact_id in ids:
        owner = artifact_owner(artifact_id)
        if owner is None:
            raise MissingArtifactError()
        if conversation_id is not None and owner != conversation_id:
            raise UnauthorizedArtifactError()


def validate_media_request(request: MediaRequest, *,
                           conversation_id: str | None = None,
                           artifact_owner: ArtifactOwnerLookup | None = None) -> MediaRequest:
    """Validate a media request in place and return it.

    Raises one of the media errors with a clear Arabic message. Client-supplied
    MIME types are never trusted; formats are validated against allowed lists
    and mapped server-side to MIME types.
    """
    if request.media_type not in MEDIA_TYPES:
        raise UnsupportedMediaTypeError()
    if request.operation not in MEDIA_OPERATIONS.get(request.media_type, ()):
        raise InvalidMediaRequestError("العملية غير مدعومة لهذا النوع من الوسائط")

    prompt = (request.prompt or "").strip()
    if request.operation in ("generate", "edit") and not prompt:
        raise InvalidMediaRequestError("وصف الوسائط مطلوب")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise InvalidMediaRequestError("وصف الوسائط أطول من الحد المسموح")
    if request.negative_prompt is not None:
        request.negative_prompt = request.negative_prompt.strip() or None
        if request.negative_prompt and len(request.negative_prompt) > MAX_PROMPT_CHARS:
            raise InvalidMediaRequestError("الوصف السلبي أطول من الحد المسموح")
    request.prompt = prompt

    if request.operation == "edit" and not request.input_artifact_id:
        raise MissingArtifactError("التعديل يتطلب ملف إدخال")

    if request.aspect_ratio is not None and request.aspect_ratio not in ASPECT_RATIOS:
        raise InvalidMediaRequestError("نسبة الأبعاد غير مدعومة")

    for name, value in (("العرض", request.width), ("الارتفاع", request.height)):
        if value is None:
            continue
        if not isinstance(value, int) or isinstance(value, bool):
            raise InvalidDimensionsError()
        if value < MIN_DIMENSION or value > MAX_DIMENSION:
            raise InvalidDimensionsError()

    if request.duration_seconds is not None:
        if not isinstance(request.duration_seconds, (int, float)) \
                or isinstance(request.duration_seconds, bool):
            raise InvalidDurationError()
        if request.duration_seconds <= 0 or request.duration_seconds > MAX_DURATION_SECONDS:
            raise InvalidDurationError()

    fmt = (request.output_format or "").strip().lower()
    if fmt not in OUTPUT_FORMATS.get(request.media_type, ()):
        raise UnsupportedFormatError()
    request.output_format = fmt

    if not request.provider or request.provider == "auto":
        request.provider = "auto"
    elif not PROVIDER_NAME_RE.match(request.provider):
        raise InvalidProviderModelError()
    if request.model is not None:
        request.model = request.model.strip() or None
        if request.model and (len(request.model) > MAX_MODEL_CHARS or "\n" in request.model):
            raise InvalidProviderModelError()

    _validate_metadata(request.metadata)
    _validate_artifacts(request, conversation_id=conversation_id,
                        artifact_owner=artifact_owner)
    return request


def validate_media_result(result: MediaResult) -> MediaResult:
    """Validate a normalized provider result (never a raw vendor payload)."""
    if result.media_type not in MEDIA_TYPES:
        raise UnsupportedMediaTypeError()
    if result.status not in MEDIA_JOB_STATUSES:
        raise InvalidMediaRequestError("حالة نتيجة الوسائط غير معروفة")
    if not result.provider or not PROVIDER_NAME_RE.match(result.provider):
        raise InvalidProviderModelError()
    if not result.provider_job_id or len(result.provider_job_id) > 512:
        raise InvalidMediaRequestError("معرّف مهمة المزوّد غير صالح")
    if result.status == "completed":
        if not result.artifact_id:
            raise InvalidMediaRequestError("النتيجة المكتملة تتطلب معرّف ملف")
        if not result.mime_type:
            raise InvalidMediaRequestError("النتيجة المكتملة تتطلب نوع MIME")
    if result.mime_type is not None and not re.match(r"^[\w.+-]+/[\w.+-]+$", result.mime_type):
        raise InvalidMediaRequestError("نوع MIME غير صالح")
    for value in (result.width, result.height):
        if value is not None and (not isinstance(value, int) or value <= 0):
            raise InvalidMediaRequestError("أبعاد النتيجة غير صالحة")
    if result.duration_seconds is not None:
        if not isinstance(result.duration_seconds, (int, float)) \
                or result.duration_seconds <= 0:
            raise InvalidMediaRequestError("مدة النتيجة غير صالحة")
    _validate_metadata(result.metadata)
    return result
