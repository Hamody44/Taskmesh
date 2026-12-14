"""Canonical executor provider IDs (no imports from the executor module)."""
from __future__ import annotations

GEMINI_EXECUTOR = "gemini"
CLOUDFLARE_EXECUTOR = "cloudflare"
OPENROUTER_EXECUTOR = "openrouter"
CUSTOM_EXECUTOR = "custom"

# Cohere is the coordinator only and is never a valid executor.
COORDINATOR = "cohere"

FORBIDDEN_PROVIDERS = frozenset({"cohere", "claude", "anthropic", "groq", "mistral"})
