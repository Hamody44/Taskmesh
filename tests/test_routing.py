"""Routing tests: Cohere coordinator validation and deterministic fallback."""
from __future__ import annotations

import pytest

from app import routing
from app.allowlist import PROVIDER_MODEL_ALLOWLIST, enabled_executors
from app.executors_provider_ids import FORBIDDEN_PROVIDERS
from app.http_client import ProviderError


GEMINI_MODEL = "gemini-2.0-flash"
CF_MODEL = "@cf/meta/llama-3.1-8b-instruct"
OR_MODEL = "meta-llama/llama-3.3-70b-instruct:free"


def _cohere_response(content: str) -> dict:
    return {"message": {"content": [{"type": "text", "text": content}]}}


def test_cohere_is_never_an_executor():
    pool = enabled_executors()
    assert "cohere" not in pool
    assert FORBIDDEN_PROVIDERS >= {"cohere", "claude", "groq", "mistral"}


def test_executor_pool_contains_all_three_providers():
    assert set(enabled_executors()) == {"gemini", "cloudflare", "openrouter"}


def test_coordinate_accepts_valid_provider_model_pair(monkeypatch):
    calls = []

    def fake_post(url, payload, headers=None, timeout=120):
        calls.append((url, payload))
        return _cohere_response(
            f'{{"provider":"gemini","model":"{GEMINI_MODEL}","reason":"short prompt"}}'
        )

    monkeypatch.setattr(routing, "post_json", fake_post)
    decision = routing.coordinate("اكتب قصيدة")
    assert decision.provider == "gemini"
    assert decision.model == GEMINI_MODEL
    assert calls and calls[0][0] == "https://api.cohere.com/v2/chat"
    body = calls[0][1]
    assert body["response_format"] == {"type": "json_object"}
    # The coordinator request carries no provider credentials.
    assert "test-gemini-key" not in str(body)
    assert "test-cf-token" not in str(body)
    assert "test-openrouter-key" not in str(body)


@pytest.mark.parametrize("payload", [
    f'{{"provider":"cohere","model":"command-r7b-12-2024","reason":"self"}}',
    f'{{"provider":"claude","model":"claude-3","reason":"x"}}',
    f'{{"provider":"groq","model":"llama","reason":"x"}}',
    f'{{"provider":"mistral","model":"mistral-large","reason":"x"}}',
    f'{{"provider":"gemini","model":"gemini-2.5-pro","reason":"paid model"}}',
    f'{{"provider":"openrouter","model":"openai/gpt-4o","reason":"paid"}}',
    f'{{"provider":"openrouter","model":"meta-llama/llama-3.3-70b-instruct","reason":"no :free suffix"}}',
    f'{{"provider":"unknown","model":"{GEMINI_MODEL}","reason":"x"}}',
    '{"task":"اكتب القصيدة كاملة"}',
    'سأنفذ المهمة بنفسي: إليك القصيدة…',
])
def test_coordinate_rejects_disallowed_provider_model_pairs(payload, monkeypatch):
    monkeypatch.setattr(routing, "post_json", lambda *a, **k: _cohere_response(payload))
    decision = routing.coordinate("اكتب قصيدة")
    assert decision.provider is None
    assert decision.model is None


def test_coordinate_handles_garbage_and_code_fences(monkeypatch):
    empty = routing.parse_coordinator_answer("no json at all", enabled_executors())
    assert empty.provider is None
    fenced = routing.parse_coordinator_answer(
        f'```json\n{{"provider":"cloudflare","model":"{CF_MODEL}","reason":"r"}}\n```',
        enabled_executors(),
    )
    assert fenced.provider == "cloudflare"
    assert fenced.model == CF_MODEL
    assert routing.parse_coordinator_answer("", enabled_executors()).provider is None


def test_coordinate_network_or_rate_limit_returns_fallback(monkeypatch):
    def fail(*args, **kwargs):
        raise ProviderError("HTTP 429 rate limited", retryable=True, quota=True)

    monkeypatch.setattr(routing, "post_json", fail)
    decision = routing.recommend("fixed-id", "المهمة")
    assert decision.provider == routing.fallback_decision("fixed-id").provider
    assert decision.provider in enabled_executors()


def test_fallback_is_deterministic_and_enabled_only():
    for task_id in ["a", "b", "abc", "task-123", "x" * 50]:
        first = routing.fallback_decision(task_id)
        second = routing.fallback_decision(task_id)
        assert first.provider == second.provider
        assert first.provider in enabled_executors()


def test_fallback_covers_all_enabled_executors():
    picks = {routing.fallback_decision(f"task-{i}").provider for i in range(60)}
    assert picks == set(enabled_executors())


def test_fallback_respects_disabled_providers(monkeypatch):
    monkeypatch.setenv("ENABLE_GEMINI", "false")
    monkeypatch.setenv("ENABLE_OPENROUTER", "false")
    assert enabled_executors() == ["cloudflare"]
    assert routing.fallback_decision("anything").provider == "cloudflare"


def test_recommend_skips_disabled_coordinator_choice(monkeypatch):
    monkeypatch.setenv("ENABLE_GEMINI", "false")

    def fake_post(*args, **kwargs):
        return _cohere_response(
            f'{{"provider":"gemini","model":"{GEMINI_MODEL}","reason":"r"}}'
        )

    monkeypatch.setattr(routing, "post_json", fake_post)
    decision = routing.recommend("id-1", "المهمة")
    assert decision.provider != "gemini"
    assert decision.provider in enabled_executors()


def test_allowlist_covers_all_enabled_providers():
    assert set(PROVIDER_MODEL_ALLOWLIST.keys()) >= set(enabled_executors())
    for provider, models in PROVIDER_MODEL_ALLOWLIST.items():
        assert models, f"allowlist for {provider} is empty"
    for model in PROVIDER_MODEL_ALLOWLIST["openrouter"]:
        assert model.endswith(":free")


def test_model_for_executor_keeps_recommended_model_for_matching_executor():
    from app.routing import model_for_executor

    assert model_for_executor(
        "openrouter", "openrouter", "meta-llama/llama-3.3-70b-instruct:free"
    ) == "meta-llama/llama-3.3-70b-instruct:free"


def test_model_for_executor_falls_back_to_configured_model_on_mismatch():
    from app.routing import model_for_executor

    assert model_for_executor(
        "gemini", "openrouter", "meta-llama/llama-3.3-70b-instruct:free"
    ) == "gemini-2.0-flash"


def test_model_for_executor_uses_allowlist_when_nothing_configured(monkeypatch):
    from app.routing import model_for_executor

    monkeypatch.setenv("GEMINI_MODEL", "")
    model = model_for_executor("gemini", "openrouter", "google/gemma-3-27b-it:free")
    assert model in {"gemini-2.0-flash", "gemini-2.0-flash-lite",
                     "gemini-3.5-flash-lite", "gemini-1.5-flash", "gemini-1.5-flash-8b"}


def test_model_for_executor_never_returns_other_providers_model():
    from app.allowlist import model_allowed
    from app.routing import model_for_executor

    model = model_for_executor(
        "cloudflare", "openrouter", "google/gemma-3-27b-it:free"
    )
    assert model_allowed("cloudflare", model)
