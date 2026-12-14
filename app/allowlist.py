"""Server-side allowlist of free-tier executor models.

Cohere (the coordinator) may only recommend provider/model pairs listed here.
Never trust arbitrary provider or model IDs returned by a coordinator.

HOW TO UPDATE THIS ALLOWLIST
----------------------------
Before adding or removing a model, check the provider's current pricing and
model availability:

- Gemini (Google AI Studio): https://ai.google.dev/pricing — keep only models
  with a free tier.
- Cloudflare Workers AI: https://developers.cloudflare.com/workers-ai/platform/pricing/
  — free daily neuron allocation applies to these model IDs.
- OpenRouter: https://openrouter.ai/models?max_price=0 — model IDs MUST end
  with ":free" (enforced structurally below as well); never list a paid
  variant, and never fall back to one.

Model IDs selected through the environment (GEMINI_MODEL, CLOUDFLARE_MODEL,
OPENROUTER_MODEL) or recommended by the coordinator must appear here. If a
free model is unavailable, the application returns a clear error or tries
another eligible free executor; it never silently switches to a paid model.
"""
from __future__ import annotations

from .config import Settings, get_settings
from .executors_provider_ids import (
    CLOUDFLARE_EXECUTOR,
    CUSTOM_EXECUTOR,
    GEMINI_EXECUTOR,
    OPENROUTER_EXECUTOR,
)

PROVIDER_MODEL_ALLOWLIST: dict[str, frozenset[str]] = {
    GEMINI_EXECUTOR: frozenset({
        "gemini-3.5-flash-lite",
    }),
    CLOUDFLARE_EXECUTOR: frozenset({
        "@cf/meta/llama-3.1-8b-instruct",
        "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
        "@cf/qwen/qwen2.5-coder-32b-instruct",
    }),
    OPENROUTER_EXECUTOR: frozenset({
        "recursive/flint-v1.1:free",
        "nvidia/nemotron-3.5-lightning:free",
        "meta/muse-ember-1.1:free",
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        "liquid/lfm-3-1.7b:free",
    }),
}


def model_allowed(provider: str, model: str | None) -> bool:
    """True only when the pair is on the explicit allowlist (free models only)."""
    if not model:
        return False
    if provider == CUSTOM_EXECUTOR:
        # Self-hosted endpoint: the configured model is the whole allowlist,
        # so the coordinator can never pick an arbitrary model ID for it.
        return bool(model) and model == get_settings().custom_llm_model
    allowed = PROVIDER_MODEL_ALLOWLIST.get(provider)
    if allowed is None or model not in allowed:
        return False
    if provider == OPENROUTER_EXECUTOR and not model.endswith(":free"):
        return False
    return True


def enabled_executors(settings: Settings | None = None) -> list[str]:
    """Executor pool in canonical order, filtered by the enable flags."""
    settings = settings or get_settings()
    pool = [GEMINI_EXECUTOR, CLOUDFLARE_EXECUTOR, OPENROUTER_EXECUTOR,
            CUSTOM_EXECUTOR]
    flags = {
        GEMINI_EXECUTOR: settings.enable_gemini,
        CLOUDFLARE_EXECUTOR: settings.enable_cloudflare,
        OPENROUTER_EXECUTOR: settings.enable_openrouter,
        CUSTOM_EXECUTOR: settings.enable_custom,
    }
    return [name for name in pool if flags[name]]


def configured_model_problems(settings: Settings | None = None) -> list[str]:
    """Validate environment-configured executor models against the allowlist."""
    settings = settings or get_settings()
    problems: list[str] = []
    checks = [
        (GEMINI_EXECUTOR, settings.gemini_model, settings.gemini_api_key),
        (CLOUDFLARE_EXECUTOR, settings.cloudflare_model, settings.cloudflare_api_token),
        (OPENROUTER_EXECUTOR, settings.openrouter_model, settings.openrouter_api_key),
    ]
    for provider, model, _credential in checks:
        if not model:
            continue
        if provider == OPENROUTER_EXECUTOR and not model.endswith(":free"):
            problems.append(
                f"OPENROUTER_MODEL must end with ':free' (free models only); got: {model}"
            )
            continue
        if not model_allowed(provider, model):
            problems.append(
                f"Configured {provider.upper()} model {model!r} is not on the free-tier "
                "allowlist (app/allowlist.py); refusing to use a possibly paid model."
            )
    if settings.enable_custom:
        if not settings.custom_llm_base_url:
            problems.append(
                "ENABLE_CUSTOM is on but CUSTOM_LLM_BASE_URL is empty; "
                "the custom OpenAI-compatible executor cannot run."
            )
        if not settings.custom_llm_model:
            problems.append(
                "ENABLE_CUSTOM is on but CUSTOM_LLM_MODEL is empty; "
                "the custom OpenAI-compatible executor cannot run."
            )
    return problems
