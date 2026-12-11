"""Routing tests: OpenRouter coordinator validation and deterministic fallback."""
from __future__ import annotations

import pytest

from app import routing
from app.config import ConfigError, get_settings
from app.http_client import ProviderError


def _router_response(content: str) -> dict:
    return {"choices": [{"message": {"content": content}}]}


def test_router_model_must_end_with_free():
    settings = get_settings()
    assert settings.openrouter_router_model.endswith(":free")

    object.__setattr__(settings, "openrouter_router_model", "test/paid-model")
    with pytest.raises(ConfigError, match=":free"):
        settings.validate_router_model()

    object.__setattr__(settings, "openrouter_router_model", "")
    with pytest.raises(ConfigError, match="required"):
        settings.validate_router_model()


def test_coordinate_accepts_valid_executor(monkeypatch):
    calls = []

    def fake_post(url, payload, headers=None, timeout=120):
        calls.append(url)
        return _router_response('{"provider":"cloudflare"}')

    monkeypatch.setattr(routing, "post_json", fake_post)
    assert routing.coordinate("اكتب قصيدة") == "cloudflare"
    assert calls and "openrouter.ai" in calls[0]


@pytest.mark.parametrize("content", [
    '{"provider":"claude"}',
    '{"provider":"groq"}',
    '{"provider":"openrouter"}',
    '{"provider":"GEMINI"}',
    '{"task":"اكتب قصيدة ونفذها"}',
    'سأنفذ المهمة بنفسي: إليك القصيدة…',
])
def test_coordinate_rejects_disallowed_answers(content, monkeypatch):
    monkeypatch.setattr(routing, "post_json", lambda *a, **k: _router_response(content))
    assert routing.coordinate("اكتب قصيدة") is None


def test_coordinate_handles_garbage_and_code_fences(monkeypatch):
    assert routing.parse_router_answer("no json at all") is None
    assert routing.parse_router_answer('```json\n{"provider":"gemini"}\n```') == "gemini"
    assert routing.parse_router_answer("") is None


def test_coordinate_network_error_returns_none(monkeypatch):
    def fail(*args, **kwargs):
        raise ProviderError("Temporary network error", retryable=True)

    monkeypatch.setattr(routing, "post_json", fail)
    assert routing.coordinate("أي مهمة") is None


def test_fallback_is_deterministic_and_allowed():
    for task_id in ["a", "b", "abc", "task-123", "x" * 50]:
        first = routing.fallback_executor(task_id)
        second = routing.fallback_executor(task_id)
        assert first == second
        assert first in routing.ALLOWED_EXECUTORS


def test_fallback_covers_both_executors():
    picks = {routing.fallback_executor(f"task-{i}") for i in range(50)}
    assert picks == {"gemini", "cloudflare"}


def test_recommend_uses_fallback_when_coordinator_fails(monkeypatch):
    def fail(*args, **kwargs):
        raise ProviderError("coordinator down", retryable=True)

    monkeypatch.setattr(routing, "coordinate", fail)
    assert routing.recommend_executor("fixed-id", "المهمة") == routing.fallback_executor("fixed-id")


def test_recommend_uses_coordinator_when_available(monkeypatch):
    monkeypatch.setattr(routing, "coordinate", lambda prompt: "gemini")
    assert routing.recommend_executor("any-id", "المهمة") == "gemini"


def test_coordinator_is_never_an_executor():
    """OpenRouter must not appear in the executor pool."""
    assert "openrouter" not in routing.ALLOWED_EXECUTORS
