"""Prompt enhancement for image generation.

Image models (e.g. flux-1-schnell) are English-centric: an Arabic prompt
arrives as-is and the model produces an image unrelated to the request. When
the prompt contains Arabic text, it is translated into a rich English
image-generation prompt through the existing Gemini text executor before the
provider call. Any failure — missing key, network, timeout — falls back to
the original prompt, so enhancement can never break generation.
"""
from __future__ import annotations

import re

from ..config import get_settings

_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")

_INSTRUCTION = (
    "حوّل الوصف التالي إلى prompt إنجليزي واحد غني بالتفاصيل لتوليد الصور "
    "(subject, style, lighting, composition, quality). "
    "أخرِج الـ prompt الإنجليزي فقط — بدون أي شرح أو مقدمات أو علامات اقتباس "
    "أو أسوار كود.\n\nالوصف:\n"
)


def _strip_wrappers(text: str) -> str:
    cleaned = text.strip()
    cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
    cleaned = re.sub(r"\n?```$", "", cleaned)
    return cleaned.strip().strip('"').strip("'").strip()


def enhance_image_prompt(prompt: str) -> str:
    """Return an English-enhanced prompt for image models. The original
    prompt is returned unchanged when it has no Arabic text or when the
    enhancement call fails for any reason."""
    prompt = (prompt or "").strip()
    if not prompt or not _ARABIC_RE.search(prompt):
        return prompt
    try:
        from ..executors import call_gemini

        enhanced = call_gemini(_INSTRUCTION + prompt)
        return _strip_wrappers(enhanced) or prompt
    except Exception:
        return prompt
