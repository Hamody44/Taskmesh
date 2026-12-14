"""Shared fixtures: test database and environment defaults.

All external provider and Google Drive calls are mocked in these tests; no
real API keys are used anywhere. Configured models are allowlisted free-tier
models so no paid model is ever touched.
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base


@pytest.fixture(autouse=True)
def test_env(monkeypatch):
    """Sane non-secret defaults so no real credentials are ever needed."""
    monkeypatch.setenv("COHERE_API_KEY", "test-cohere-key")
    monkeypatch.setenv("COHERE_COORDINATOR_MODEL", "command-r7b-12-2024")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "test-account")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-cf-token")
    monkeypatch.setenv("CLOUDFLARE_MODEL", "@cf/meta/llama-3.1-8b-instruct")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    monkeypatch.setenv("OPENROUTER_MODEL", "nvidia/nemotron-3.5-lightning:free")
    monkeypatch.setenv("GOOGLE_DRIVE_TOKEN_FILE", "/tmp/workshop-test-token.json")
    monkeypatch.delenv("ENABLE_GEMINI", raising=False)
    monkeypatch.delenv("ENABLE_CLOUDFLARE", raising=False)
    monkeypatch.delenv("ENABLE_OPENROUTER", raising=False)
    monkeypatch.setenv("ENABLE_AI_FAST_PATH", "false")
    yield


@pytest.fixture(autouse=True)
def no_prompt_enhancement(monkeypatch):
    """Keep media tests hermetic: prompt enhancement would otherwise call the
    real Gemini text API for Arabic prompts. Individual enhancement tests
    patch or exercise the real function explicitly."""
    monkeypatch.setattr(
        "app.media.prompt_enhancer.enhance_image_prompt",
        lambda prompt: prompt,
    )


@pytest.fixture()
def session_factory(tmp_path):
    """File-backed SQLite per test: isolated, and safe for worker threads."""
    engine = create_engine(
        f"sqlite:///{tmp_path}/workshop-test.db",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    yield factory
    engine.dispose()


@pytest.fixture()
def session(session_factory):
    with session_factory() as db:
        yield db
