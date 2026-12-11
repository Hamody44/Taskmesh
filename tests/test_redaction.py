"""Secret redaction tests: credentials never leak into stored errors or logs."""
from __future__ import annotations

from app import tasks as task_service
from app.models import ProviderCooldown, Task
from app.redaction import redact_secrets


def test_redacts_known_env_credentials():
    text = "failed with key test-gemini-key and token test-cf-token at test-account"
    redacted = redact_secrets(text)
    assert "test-gemini-key" not in redacted
    assert "test-cf-token" not in redacted
    assert "test-account" not in redacted
    assert redacted.count("[redacted]") >= 3


def test_redacts_credential_shaped_strings():
    text = "Authorization: Bearer abc123.def456 and url https://api.example.com?key=sensitive&x=1"
    redacted = redact_secrets(text)
    assert "abc123" not in redacted
    assert "sensitive" not in redacted
    assert "[redacted]" in redacted


def test_plain_text_untouched():
    assert redact_secrets("مهمة عادية بدون أسرار") == "مهمة عادية بدون أسرار"


def test_stored_task_error_is_redacted(session):
    task = Task(id="redact-1", prompt="المهمة", status="running", executor="gemini",
                created_at=1.0, attempt_count=1, max_attempts=3, drive_artifacts=[])
    session.add(task)
    session.commit()

    task_service.finish_task(
        session, "redact-1", "gemini", None,
        "HTTP 401 from provider: invalid key test-gemini-key (Bearer test-cohere-key)",
        retryable=False,
    )
    session.refresh(task)
    assert "test-gemini-key" not in (task.error or "")
    assert "test-cohere-key" not in (task.error or "")
    assert "[redacted]" in (task.error or "")
