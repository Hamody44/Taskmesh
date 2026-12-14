"""Deterministic request-intent classification.

Decides whether a user message needs sandbox execution based on the requested
action, never on tool names, commands, code blocks, or file extensions
mentioned in the text. "Explain `blender -b --python-console`" is an
explanation; "Run `blender -b scene.blend`" is an execution.

The classifier is the final safety gate: it is pure and deterministic, so an
upstream suggestion can never force the sandbox for an explanation-only
request, and an explicit execution request always keeps the sandbox.
"""
from __future__ import annotations

import re

INTENTS = (
    "explanation", "conceptual_question", "code_generation", "execution",
    "runtime_validation", "file_creation", "file_modification",
    "repository_inspection", "repository_modification", "artifact_generation",
    "troubleshooting_explanation", "ambiguous",
    "image_generation", "image_editing", "video_generation", "video_editing",
    "media_processing", "media_conversion", "media_analysis",
)

SANDBOX_MODES = (
    "execute", "validation", "artifact_generation",
    "create_or_modify_files", "repository_workflow",
)

MEDIA_MODES = ("media_provider", "sandbox_media_processing")

# Media intents route outside the normal AI/sandbox paths: generation and
# editing go to the Media Provider layer, conversion and processing may use
# the sandbox with a deterministic processor. requires_media_job marks intents
# whose work is tracked asynchronously as a MediaJob.
MEDIA_SPECS = {
    "image_generation": {"mode": "media_provider", "media_type": "image",
                         "operation": "generate", "requires_media_job": True,
                         "requires_upload": False, "requires_artifact": True},
    "image_editing": {"mode": "media_provider", "media_type": "image",
                      "operation": "edit", "requires_media_job": True,
                      "requires_upload": True, "requires_artifact": True},
    "video_generation": {"mode": "media_provider", "media_type": "video",
                         "operation": "generate", "requires_media_job": True,
                         "requires_upload": False, "requires_artifact": True},
    "video_editing": {"mode": "media_provider", "media_type": "video",
                      "operation": "edit", "requires_media_job": True,
                      "requires_upload": True, "requires_artifact": True},
    "media_processing": {"mode": "sandbox_media_processing", "media_type": "video",
                         "operation": "convert_and_edit", "requires_media_job": True,
                         "requires_upload": True, "requires_artifact": True},
    "media_conversion": {"mode": "sandbox_media_processing", "media_type": "video",
                         "operation": "convert", "requires_media_job": True,
                         "requires_upload": True, "requires_artifact": True},
    "media_analysis": {"mode": "sandbox_media_processing", "media_type": "video",
                       "operation": "analyze", "requires_media_job": False,
                       "requires_upload": True, "requires_artifact": False},
}

MEDIA_INTENTS = tuple(MEDIA_SPECS)

_MODES = {
    "execution": "execute",
    "runtime_validation": "validation",
    "artifact_generation": "artifact_generation",
    "file_creation": "create_or_modify_files",
    "file_modification": "create_or_modify_files",
    "repository_inspection": "repository_workflow",
    "repository_modification": "repository_workflow",
}

_REASONS = {
    "explanation": "The user asked for an explanation only.",
    "conceptual_question": "The user asked a conceptual or comparison question.",
    "code_generation": "The user asked for code, not for execution.",
    "execution": "The user explicitly requested that a command be executed.",
    "runtime_validation": "The user asked to validate behavior in the runtime.",
    "file_creation": "The user asked for a real file to be produced.",
    "file_modification": "The user asked to modify real files.",
    "repository_inspection": "The user asked to inspect a real repository.",
    "repository_modification": "The user asked for a real repository workflow.",
    "artifact_generation": "The user asked for a real downloadable artifact.",
    "troubleshooting_explanation": "The user asked for an explanation of an error.",
    "ambiguous": "The request is ambiguous; clarification is safer than execution.",
    "image_generation": "The user requested a generated image.",
    "image_editing": "The user requested an edit to an existing image.",
    "video_generation": "The user requested a generated video.",
    "video_editing": "The user requested an edit to an existing video.",
    "media_processing": "The user requested file processing and editing.",
    "media_conversion": "The user requested converting media to another format.",
    "media_analysis": "The user asked to analyze existing media.",
}

_TASHKEEL = re.compile("[\u064b-\u0652\u0640]")
_CODE_BLOCK = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE = re.compile(r"`[^`\n]*`")

REPO_OBJECT = r"(?:repository|repo|github|المستودع|مستودع)"
FILE_OBJECT = r"(?:files?|project|codebase|code|repository|repo|branch|الملفات?|المشروع|الكود|السكربت|المستودع|الفرع)"


def _decision(intent: str, *, needs_repository: bool = False,
              needs_file_output: bool = False,
              needs_runtime_validation: bool = False,
              media_type: str | None = None, operation: str | None = None,
              requires_media_job: bool = False, requires_upload: bool = False,
              requires_artifact: bool = False) -> dict:
    media = MEDIA_SPECS.get(intent)
    needs_sandbox = intent in _MODES or (
        bool(media) and media["mode"] == "sandbox_media_processing"
    )
    return {
        "intent": intent,
        "mode": "sandbox" if needs_sandbox else (
            media["mode"] if media else "ai_only"
        ),
        "needs_sandbox": needs_sandbox,
        "sandbox_mode": _MODES.get(intent),
        "needs_repository": needs_repository,
        "needs_file_output": needs_file_output,
        "needs_runtime_validation": needs_runtime_validation,
        "media_type": media_type if media_type is not None else (
            media["media_type"] if media else None
        ),
        "operation": operation if operation is not None else (
            media["operation"] if media else None
        ),
        "requires_media_job": requires_media_job or bool(media and media["requires_media_job"]),
        "requires_upload": requires_upload or bool(media and media["requires_upload"]),
        "requires_artifact": requires_artifact or bool(media and media["requires_artifact"]),
        "reason": _REASONS[intent],
    }


def _normalize(text: str) -> str:
    text = _TASHKEEL.sub("", text).lower()
    for src, dst in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي")):
        text = text.replace(src, dst)
    text = _CODE_BLOCK.sub(" ", text)
    text = _INLINE_CODE.sub(" ", text)
    return text


def _has(text: str, pattern: str) -> bool:
    return re.search(pattern, text, re.IGNORECASE | re.DOTALL) is not None


def _classify(text: str) -> dict:
    prose = _normalize(text)
    if not prose.strip():
        return _decision("ambiguous")

    ambiguous = (
        r"\b(handle|deal with|work with|do something with|process)\s+(this|that|it)\b"
        r"|تعامل مع|اشتغل علي|اعالج ه"
    )
    if _has(prose, ambiguous):
        return _decision("ambiguous")

    explanation = (
        r"\b(explain|explanation|walk me through|what does|what do|what is|"
        r"what's|whats|what are|how does|how do|how to|why\b|difference|differ|"
        r"compare|versus|\bvs\b|meaning of|what .* mean)\b"
        r"|اشرح|فسر|وضح|ما معني|ماذا يعني|ما هو|ما هي|كيف يعمل|كيف تعمل|كيف يمكن"
        r"|لماذا|ما الفرق|الفرق بين|قارن|مقارنه|يعني ايه|شو معني|ايش معني"
    )
    conceptual = (
        r"what (?:does|do|is|are|was|were)|how (?:does|do|can|to)"
        r"|difference|differ|compare|versus|\bvs\b"
        r"|ما معني|ماذا يعني|ما هو|ما هي|كيف يعمل|كيف تعمل|كيف يمكن"
        r"|ما الفرق|الفرق بين|قارن|مقارنه"
    )
    error_words = (
        r"\b(error|errors|fail|fails|failed|failing|failure|broken|crash|"
        r"not work|doesn't work|does not work)\b"
        r"|خطا|فشل|تفشل|يفشل|لا تعمل|لا يعمل|مش شغال|مشكله|خلل|انهار"
    )
    if _has(prose, explanation):
        if _has(prose, error_words):
            return _decision("troubleshooting_explanation")
        if _has(prose, conceptual):
            return _decision("conceptual_question")
        return _decision("explanation")

    # Media intents: keyed on the requested action plus an image/video object,
    # never on tool names alone. They win over artifact_generation because the
    # artifact pattern also matches "create an image". Code-authoring context
    # ("write code to convert…") stays AI-only per the code_generation rule,
    # and Blender/Godot rendering keeps the existing sandbox path.
    _IMAGE_OBJECT = r"(?:image|picture|photo|illustration|artwork|صورة|صوره|صور)"
    _VIDEO_OBJECT = r"(?:video|clip|animation|فيديو|مقطع|أنيميشن|انيميشن)"
    _render_tool = r"\b(?:blender|godot)\b|(?:بلندر|جودوت)"
    _render_word = r"\brender(?:ing)?\b|(?:ريندر|رندر)"
    _code_authoring = (
        r"\b(?:code|scripts?|program|snippet|function)\b"
        r"|(?:كود|سكربت|سكريبت|برنامج|داله|دالة)"
    )
    _image_media_gen = (
        r"\b(?:create|generate|make|draw|produce|design)\b.{0,40}" + _IMAGE_OBJECT
        + r"|(?:انشئ|انشاء|أنشئ|ولد|توليد|اعمل|صمم|ارسم).{0,25}(?:صوره|صورة|صور)"
    )
    _video_media_gen = (
        r"\b(?:create|generate|make|produce|design)\b.{0,40}" + _VIDEO_OBJECT
        + r"|(?:انشئ|انشاء|أنشئ|ولد|توليد|اعمل|صمم).{0,25}(?:فيديو|مقطع|أنيميشن|انيميشن)"
    )
    if not _has(prose, _code_authoring):
        if _has(prose, _video_media_gen):
            return _decision("video_generation")
        if _has(prose, _image_media_gen) and not (
            _has(prose, _render_tool) and _has(prose, _render_word)
        ):
            return _decision("image_generation")

        _image_media_edit = (
            r"\b(?:edit|modify|retouch|enhance|upscale|restore|inpaint)\b.{0,40}" + _IMAGE_OBJECT
            + r"|\b(?:remove|erase|drop)\b.{0,25}\b(?:the )?(?:background|watermark)\b.{0,25}"
            + _IMAGE_OBJECT + r"?"
            + r"|(?:عدل|عدّل|حرر|غير|احذف|ازل|أزل|حسّن|حسن).{0,25}(?:صوره|صورة|الخلفية|العلامة)"
        )
        if _has(prose, _image_media_edit):
            return _decision("image_editing")

        _video_media_edit = (
            r"\b(?:edit|retouch|enhance|colorize|restyle)\b.{0,40}" + _VIDEO_OBJECT
            + r"|(?:عدل|عدّل|حرر|غير|حسّن|حسن).{0,25}(?:فيديو|مقطع)"
        )
        if _has(prose, _video_media_edit):
            return _decision("video_editing")

        _media_process = (
            r"\b(?:convert|compress|resize|rescale|downscale)\b.{0,40}"
            r"\b(?:video|audio|image|clip|mp4|mp3|mov|webm|gif|wav|فيديو|صوت|صورة)\b"
            + r"|\b(?:add|embed|burn|overlay)\b.{0,25}\bsubtitles?\b"
            + r"|\b(?:trim|cut|splice|concatenate|merge|stitch)\b.{0,30}"
            r"\b(?:video|audio|clip|mp4|mp3|فيديو|صوت)\b"
            + r"|\b(?:extract|grab)\b.{0,25}\b(?:frames?|thumbnails?|audio)\b.{0,25}"
            r"\b(?:from|of)\b.{0,25}(?:video|clip|فيديو|مقطع)"
            + r"|(?:حوّل|حول|ضغط|اضغط).{0,30}(?:فيديو|الفيديو|الصوت|صوت|mp4|mp3)"
            + r"|(?:اضف|أضف|ادمج).{0,20}(?:ترجمه|ترجمة|subtitles?)"
            + r"|(?:قص|قطع|دمج|تقطيع).{0,25}(?:فيديو|مقطع|الفيديو)"
        )
        if _has(prose, _media_process):
            media_type = (
                "image"
                if _has(prose, _IMAGE_OBJECT) and not _has(prose, _VIDEO_OBJECT)
                else "video"
            )
            if _has(prose, r"\bconvert\b|\bresize\b|\brescale\b|\bdownscale\b|(?:حوّل|حول)"):
                return _decision("media_conversion", media_type=media_type)
            return _decision("media_processing", media_type=media_type)

        _media_analysis = (
            r"\b(?:analy[sz]e|inspect|probe)\b.{0,30}" + _VIDEO_OBJECT
            + r"|(?:حلل|فحص).{0,20}(?:فيديو|مقطع)"
        )
        if _has(prose, _media_analysis):
            return _decision("media_analysis")

    artifact = (
        r"\b(create|generate|make|produce|export|save|give me)\b.{0,30}"
        r"\b(real |actual )?(files?|\.(blend|png|jpe?g|zip|tscn|gd)\b|image|"
        r"photo|picture|render|project|archive|downloadable)\b"
        r"|\b(download it|downloadable|for download|able to download)\b"
        r"|(انشئ|اعمل|صمم|ولد|صدر|احفظ|حفظ).{0,25}"
        r"(ملف|صوره|صورة|ارشيف|مشروع حقيقي)"
        r"|قابل للتنزيل|لي تنزيله|احفظه كملف"
    )
    if _has(prose, artifact):
        return _decision("artifact_generation", needs_file_output=True)

    code_gen = (
        r"\b(write|create|generate|build|make|draft)\b.{0,30}"
        r"\b(scripts?|code|commands?|functions?|program|snippet|scenes?|prompts?)\b"
        r"|(اكتب|انشئ|ولد|اعمل لي|صمم).{0,30}"
        r"(سكربت|سكريبت|سكرايب|كود|امر|داله|برنامج|برمجي|مشهد|برومبت|وصف)"
    )
    if _has(prose, code_gen):
        return _decision("code_generation")

    repo_modification = (
        r"\b(commit|pull request|\bpr\b|merge|push|clone)\b.{0,40}" + REPO_OBJECT + r"?"
        + r"|\b(create|open|make)\b.{0,20}\b(pull request|branch)\b"
        + r"|\bfix\w*\b.{0,30}" + REPO_OBJECT
        + r"|كوميت|طلب دمج|طلب سحب|انشئ فرع|اعمل فرع|ادفع التغييرات|استنسخ المستودع"
    )
    if _has(prose, repo_modification):
        return _decision("repository_modification", needs_repository=True)

    repo_inspection = (
        r"\b(inspect|explore|review|read|list|look at|show me|examine)\b.{0,40}"
        r"\b(actual |project |repository |repo |github )?files?\b"
        + r"|\b(inspect|examine|look at|read)\b.{0,30}" + REPO_OBJECT
        + r"|(افحص|فحص|اقرا|استعرض|شوف).{0,25}(ملفات|محتوي)?" + REPO_OBJECT
    )
    if _has(prose, repo_inspection):
        return _decision("repository_inspection", needs_repository=True)

    file_modification = (
        r"\b(modify|edit|update|change|fix|refactor|patch)\b.{0,30}" + FILE_OBJECT
        + r"|\bapply the (fix|changes)\b"
        + r"|(عدل|طبق|صحح|عدّل).{0,20}" + FILE_OBJECT
        + r"|طبق التعديل|طبق الاصلاح|عدل الملفات"
    )
    if _has(prose, file_modification):
        return _decision("file_modification")

    file_creation = (
        r"\b(save|write|store)\b.{0,25}\b(to|as|into)\b.{0,10}\b(a )?files?\b"
        r"|(احفظ|اكتب|خزن).{0,20}(في ملف|كملف|الى ملف)"
    )
    if _has(prose, file_creation):
        return _decision("file_creation", needs_file_output=True)

    validation = (
        r"\b(test|check|verify|validate|confirm|make sure|ensure|reproduce)\b"
        r".{0,35}\b(whether|that\b|if\b|works?|work\b|passes?|installed|"
        r"available|produces|expected|opens?|can\b|script|code|it\b)\b"
        r"|\brun\b.{0,20}\bthe\b.{0,10}\btests?\b"
        r"|(اختبر|تحقق|تاكد|جرب|كرر التنفيذ|اعده تشغيل).{0,30}"
        r"(ان|اذا|هل|السكربت|الكود|الامر)?"
        r"|اختبر|تحقق من|تاكد من"
    )
    if _has(prose, validation):
        return _decision("runtime_validation", needs_runtime_validation=True)

    execution = (
        r"\b(run|execute|launch|start|install|compile|render|build)\b"
        r"|(شغل|تشغيل|نفذ|تنفيذ|قم بالتشغيل|قم بالتنفيذ|اجر)"
    )
    if _has(prose, execution):
        return _decision("execution", needs_runtime_validation=True)

    return _decision("ambiguous")


def validate_decision(decision: dict) -> dict:
    """Coerce an untrusted decision dict into the allowed schema; unknown
    values fall back to the safe ambiguous default."""
    intent = decision.get("intent")
    if intent not in INTENTS:
        intent = "ambiguous"
    mode = decision.get("sandbox_mode")
    if mode not in SANDBOX_MODES:
        mode = _MODES.get(intent)
    media = MEDIA_SPECS.get(intent)
    execution_mode = decision.get("mode")
    if media is not None:
        if execution_mode not in (media["mode"],):
            execution_mode = media["mode"]
    elif execution_mode not in ("ai_only", "sandbox"):
        execution_mode = "sandbox" if intent in _MODES else "ai_only"
    media_type = decision.get("media_type")
    if media_type not in ("image", "video", "audio", None):
        media_type = media["media_type"] if media else None
    operation = decision.get("operation")
    if operation not in ("generate", "edit", "convert", "convert_and_edit",
                         "analyze", None):
        operation = media["operation"] if media else None
    return {
        "intent": intent,
        "mode": execution_mode,
        "needs_sandbox": bool(decision.get("needs_sandbox", intent in _MODES)),
        "sandbox_mode": mode,
        "needs_repository": bool(decision.get("needs_repository", False)),
        "needs_file_output": bool(decision.get("needs_file_output", False)),
        "needs_runtime_validation": bool(decision.get("needs_runtime_validation", False)),
        "media_type": media_type,
        "operation": operation,
        "requires_media_job": bool(
            decision.get("requires_media_job", bool(media and media["requires_media_job"]))
        ),
        "requires_upload": bool(
            decision.get("requires_upload", bool(media and media["requires_upload"]))
        ),
        "requires_artifact": bool(
            decision.get("requires_artifact", bool(media and media["requires_artifact"]))
        ),
        "reason": str(decision.get("reason") or _REASONS[intent])[:500],
    }


def classify_intent(text: str) -> dict:
    """Classify one user message independently of any previous decision."""
    return validate_decision(_classify(text or ""))
