"""Shared fixtures: in-memory database and environment defaults.

All external provider and Google Drive calls are mocked in these tests; no
real API keys are used anywhere.
"""
from __future__ import annotations

import threading

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base


@pytest.fixture(autouse=True)
def test_env(monkeypatch):
    """Sane non-secret defaults so no real credentials are ever needed."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-router-key")
    monkeypatch.setenv("OPENROUTER_ROUTER_MODEL", "test/router-model:free")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "test-account")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-cf-token")
    monkeypatch.setenv("CLOUDFLARE_MODEL", "@cf/test/model")
    monkeypatch.setenv("GOOGLE_DRIVE_TOKEN_FILE", "/tmp/workshop-test-token.json")
    yield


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
