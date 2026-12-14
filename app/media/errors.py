"""Internal media-layer errors with safe Arabic messages.

These are never returned raw to the frontend; the API layer maps them to
HTTPException with the same Arabic text (no provider details, no paths).
"""
from __future__ import annotations


class MediaError(Exception):
    """Base class for all media-layer errors."""

    code = "media_error"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.default_message)

    @property
    def default_message(self) -> str:
        return "حدث خطأ في معالجة الوسائط"


class InvalidMediaRequestError(MediaError):
    code = "invalid_media_request"

    @property
    def default_message(self) -> str:
        return "طلب الوسائط غير صالح"


class UnsupportedMediaTypeError(MediaError):
    code = "unsupported_media_type"

    @property
    def default_message(self) -> str:
        return "نوع الوسائط غير مدعوم"


class InvalidDimensionsError(MediaError):
    code = "invalid_dimensions"

    @property
    def default_message(self) -> str:
        return "أبعاد الصورة أو الفيديو خارج الحدود المسموحة"


class InvalidDurationError(MediaError):
    code = "invalid_duration"

    @property
    def default_message(self) -> str:
        return "مدة الفيديو خارج الحدود المسموحة"


class UnsupportedFormatError(MediaError):
    code = "unsupported_format"

    @property
    def default_message(self) -> str:
        return "صيغة الملف غير مدعومة"


class MissingArtifactError(MediaError):
    code = "missing_artifact"

    @property
    def default_message(self) -> str:
        return "الملف المطلوب غير موجود"


class UnauthorizedArtifactError(MediaError):
    code = "unauthorized_artifact"

    @property
    def default_message(self) -> str:
        return "لا يمكن الوصول إلى هذا الملف من هذه المحادثة"


class UnavailableProviderError(MediaError):
    code = "unavailable_provider"

    @property
    def default_message(self) -> str:
        return "مزوّد الوسائط غير متوفر حالياً"


class InvalidProviderModelError(MediaError):
    code = "invalid_provider_model"

    @property
    def default_message(self) -> str:
        return "الموديل المطلوب غير مدعوم من المزوّد"


class MediaTemporaryError(MediaError):
    """Transient failure (network, throttling): a retry may succeed."""

    code = "media_temporary_error"

    @property
    def default_message(self) -> str:
        return "تعذر الاتصال بمزوّد الوسائط مؤقتاً، أعد المحاولة لاحقاً"


class MediaPermanentError(MediaError):
    """Permanent failure (invalid request, unsupported model): retrying the
    same request will not succeed."""

    code = "media_permanent_error"

    @property
    def default_message(self) -> str:
        return "فشل طلب الوسائط بشكل نهائي"
