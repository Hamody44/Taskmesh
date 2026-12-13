"""Allowlist and configuration validation tests (free-model enforcement)."""
from __future__ import annotations

import pytest

from app.allowlist import configured_model_problems, model_allowed
from app.config import ConfigError, get_settings
from app.executors import call_gemini, call_openrouter
from app.http_client import ProviderError


def test_openrouter_models_must_end_with_free():
    assert model_allowed("openrouter", "recursive/flint-v1.1:free")
    assert model_allowed("openrouter", "nvidia/nemotron-3.5-lightning:free")
    assert model_allowed("openrouter", "meta/muse-ember-1.1:free")
    assert model_allowed("openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free")
    assert model_allowed("openrouter", "liquid/lfm-3-1.7b:free")
    assert not model_allowed("openrouter", "google/gemma-4-31b-it:free")
    assert not model_allowed("openrouter", "openai/gpt-4o")
    assert not model_allowed("openrouter", "meta-llama/llama-3.3-70b-instruct")
    assert not model_allowed("openrouter", None)


def test_new_free_models_are_allowlisted():
    assert model_allowed("gemini", "gemini-3.5-flash-lite")
    assert not model_allowed("gemini", "gemini-3.5-flash-lite:free")
    assert not model_allowed("openrouter", "nvidia/nemotron-3.5-lightning")


def test_unknown_providers_and_models_are_rejected():
    assert not model_allowed("cohere", "command-r7b-12-2024")
    assert not model_allowed("claude", "claude-3-sonnet")
    assert not model_allowed("gemini", "gemini-2.5-pro")
    assert not model_allowed("cloudflare", "@cf/some/paid-model")


def test_configured_models_on_allowlist_pass_validation():
    assert configured_model_problems() == []


def test_paid_openrouter_model_is_rejected(monkeypatch):
    monkeypatch.setenv("OPENROUTER_MODEL", "openai/gpt-4o")
    problems = configured_model_problems()
    assert any(":free" in problem for problem in problems)


def test_paid_looking_gemini_model_is_rejected(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-pro")
    problems = configured_model_problems()
    assert any("allowlist" in problem for problem in problems)


def test_executor_refuses_model_outside_allowlist(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("no provider call may happen for a disallowed model")

    monkeypatch.setattr("app.executors.post_json", fail)
    with pytest.raises(ProviderError, match="allowlist|paid"):
        call_gemini("المهمة", model="gemini-2.5-pro")
    with pytest.raises(ProviderError, match="free"):
        call_openrouter("المهمة", model="openai/gpt-4o")


def test_executor_refuses_when_credential_missing(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(ProviderError, match="not configured"):
        call_gemini("المهمة")


def test_disabled_provider_is_removed_from_pool(monkeypatch):
    monkeypatch.setenv("ENABLE_OPENROUTER", "false")
    from app.allowlist import enabled_executors

    assert "openrouter" not in enabled_executors()


def test_invalid_coordinator_model_still_boots_but_skips_coordinator(monkeypatch):
    """Missing Cohere settings fall back deterministically instead of failing."""
    monkeypatch.delenv("COHERE_API_KEY")
    from app import routing

    decision = routing.recommend("some-id", "المهمة")
    assert decision.provider == routing.fallback_decision("some-id").provider


def test_database_validation_unchanged(monkeypatch):
    monkeypatch.setenv("WORKSHOP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@db:5432/workshop")
    get_settings().validate_database()
    monkeypatch.setenv("DATABASE_URL", "sqlite:///workshop.db")
    with pytest.raises(ConfigError):
        get_settings().validate_database()


def test_gemini_allowlist_is_only_the_approved_models():
    assert model_allowed("gemini", "gemini-3.5-flash-lite")
    assert not model_allowed("gemini", "gemini-3.1-flash")
    assert not model_allowed("gemini", "gemini-2.0-flash")
