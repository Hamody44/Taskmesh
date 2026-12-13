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
)

SANDBOX_MODES = (
    "execute", "validation", "artifact_generation",
    "create_or_modify_files", "repository_workflow",
)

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
}

_TASHKEEL = re.compile("[\u064b-\u0652\u0640]")
_CODE_BLOCK = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE = re.compile(r"`[^`\n]*`")

REPO_OBJECT = r"(?:repository|repo|github|المستودع|مستودع)"
FILE_OBJECT = r"(?:files?|project|codebase|code|repository|repo|branch|الملفات?|المشروع|الكود|السكربت|المستودع|الفرع)"


def _decision(intent: str, *, needs_repository: bool = False,
              needs_file_output: bool = False,
              needs_runtime_validation: bool = False) -> dict:
    needs_sandbox = intent in _MODES
    return {
        "intent": intent,
        "mode": "sandbox" if needs_sandbox else "ai_only",
        "needs_sandbox": needs_sandbox,
        "sandbox_mode": _MODES.get(intent),
        "needs_repository": needs_repository,
        "needs_file_output": needs_file_output,
        "needs_runtime_validation": needs_runtime_validation,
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
        r"\b(scripts?|code|commands?|functions?|program|snippet|scenes?)\b"
        r"|(اكتب|انشئ|ولد|اعمل لي|صمم).{0,30}"
        r"(سكربت|سكريبت|سكرايب|كود|امر|داله|برنامج|برمجي|مشهد)"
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
    execution_mode = decision.get("mode")
    if execution_mode not in ("ai_only", "sandbox"):
        execution_mode = "sandbox" if intent in _MODES else "ai_only"
    return {
        "intent": intent,
        "mode": execution_mode,
        "needs_sandbox": bool(decision.get("needs_sandbox", intent in _MODES)),
        "sandbox_mode": mode,
        "needs_repository": bool(decision.get("needs_repository", False)),
        "needs_file_output": bool(decision.get("needs_file_output", False)),
        "needs_runtime_validation": bool(decision.get("needs_runtime_validation", False)),
        "reason": str(decision.get("reason") or _REASONS[intent])[:500],
    }


def classify_intent(text: str) -> dict:
    """Classify one user message independently of any previous decision."""
    return validate_decision(_classify(text or ""))
