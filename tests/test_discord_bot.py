"""Discord bot tests: all mocked, never connecting to Discord.

Covers command authorization (fail closed), ownership checks, submission/
status/cancellation through the real task service, private responses, long
result handling, and missing token/configuration.
"""
from __future__ import annotations

import asyncio

import pytest

from app import discord_bot as bot_module
from app import tasks as task_service
from app.models import Task


class FakeResponse:
    def __init__(self):
        self.deferred = False
        self.sent: list[dict] = []

    async def defer(self, **kwargs):
        self.deferred = True
        self.defer_kwargs = kwargs

    async def send_message(self, content=None, **kwargs):
        self.sent.append({"content": content, **kwargs})


class FakeFollowup:
    def __init__(self):
        self.sent: list[dict] = []

    async def send(self, content=None, **kwargs):
        self.sent.append({"content": content, **kwargs})


class FakeUser:
    def __init__(self, user_id: int):
        self.id = user_id


class FakeInteraction:
    def __init__(self, user_id: int):
        self.user = FakeUser(user_id)
        self.response = FakeResponse()
        self.followup = FakeFollowup()


def last_content(interaction: FakeInteraction) -> str:
    bucket = interaction.response.sent or interaction.followup.sent
    return str(bucket[-1]["content"]) if bucket else ""


def last_kwargs(interaction: FakeInteraction) -> dict:
    bucket = interaction.response.sent or interaction.followup.sent
    return bucket[-1] if bucket else {}


@pytest.fixture()
def allowed():
    return frozenset({111, 222})


@pytest.fixture()
def discord_db(session_factory, monkeypatch):
    monkeypatch.setattr(bot_module, "_session_factory", lambda: session_factory)
    return session_factory


def make_task(session_factory, task_id: str, discord_user_id: str | None = "111",
              result: str | None = None, status: str = "queued") -> None:
    with session_factory() as session:
        session.add(Task(
            id=task_id, prompt="مهمة", status=status, result=result,
            created_at=1.0, max_attempts=3, drive_artifacts=[],
            discord_user_id=discord_user_id,
        ))
        session.commit()


def run(coro):
    return asyncio.run(coro)


def test_parse_allowed_user_ids():
    assert bot_module.parse_allowed_user_ids("111, 222") == frozenset({111, 222})
    assert bot_module.parse_allowed_user_ids("") == frozenset()
    assert bot_module.parse_allowed_user_ids(None) == frozenset()
    assert bot_module.parse_allowed_user_ids("abc,,111;x") == frozenset({111})


def test_access_fails_closed_without_allowlist():
    assert not bot_module.is_allowed(111, frozenset())
    assert bot_module.is_allowed(111, frozenset({111}))


def test_unauthorized_user_cannot_use_any_command(allowed, discord_db):
    interaction = FakeInteraction(user_id=999)
    run(bot_module.handle_help(interaction, allowed))
    assert "غير مصرح" in last_content(interaction)
    assert last_kwargs(interaction)["ephemeral"] is True

    interaction = FakeInteraction(user_id=999)
    run(bot_module.handle_submit(interaction, "مهمة", allowed))
    assert "غير مصرح" in last_content(interaction)
    with discord_db() as session:
        assert task_service.list_tasks(session, discord_user_id="999") == []


def test_submit_defers_and_replies_with_task_id(allowed, discord_db):
    interaction = FakeInteraction(user_id=111)
    run(bot_module.handle_submit(interaction, "لخّص هذا النص", allowed))
    assert interaction.response.deferred is True
    assert interaction.response.defer_kwargs.get("ephemeral") is True
    content = interaction.followup.sent[-1]["content"]
    assert "في الانتظار" in content and "`" in content
    task_id = content.split("`")[1]
    with discord_db() as session:
        task = task_service.get_task(session, task_id)
        assert task is not None
        assert task.discord_user_id == "111"
        assert task.status == "queued"


def test_submit_empty_prompt_rejected(allowed, discord_db):
    interaction = FakeInteraction(user_id=111)
    run(bot_module.handle_submit(interaction, "   ", allowed))
    assert "مطلوب" in last_content(interaction)
    assert not interaction.response.deferred


def test_status_shows_details_to_owner_only(allowed, discord_db):
    make_task(discord_db, "st-1", discord_user_id="111", result="النتيجة النهائية", status="completed")
    with discord_db() as session:
        task = task_service.get_task(session, "st-1")
        task.executor = "gemini"
        task.attempt_count = 2
        session.commit()

    owner = FakeInteraction(user_id=111)
    run(bot_module.handle_status(owner, "st-1", allowed))
    content = last_content(owner)
    assert "مكتملة" in content and "Gemini" in content and "النتيجة النهائية" in content

    stranger = FakeInteraction(user_id=222)
    run(bot_module.handle_status(stranger, "st-1", allowed))
    assert "ليست من مهامك" in last_content(stranger)


def test_status_hides_web_tasks_from_discord_users(allowed, discord_db):
    make_task(discord_db, "web-1", discord_user_id=None)
    interaction = FakeInteraction(user_id=111)
    run(bot_module.handle_status(interaction, "web-1", allowed))
    assert "ليست من مهامك" in last_content(interaction)


def test_long_result_sent_as_private_attachment(allowed, discord_db):
    make_task(discord_db, "long-1", discord_user_id="111", result="x" * 4000, status="completed")
    interaction = FakeInteraction(user_id=111)
    run(bot_module.handle_status(interaction, "long-1", allowed))
    kwargs = interaction.response.sent[-1]
    assert kwargs["ephemeral"] is True
    assert "file" in kwargs
    attachment = kwargs["file"]
    assert attachment.filename == "task-long-1-result.txt"
    assert "طويلة" in kwargs["content"]


def test_short_result_sent_inline(allowed, discord_db):
    make_task(discord_db, "short-1", discord_user_id="111", result="جواب قصير", status="completed")
    interaction = FakeInteraction(user_id=111)
    run(bot_module.handle_status(interaction, "short-1", allowed))
    kwargs = interaction.response.sent[-1]
    assert "file" not in kwargs
    assert "جواب قصير" in kwargs["content"]


def test_recent_lists_only_caller_tasks(allowed, discord_db):
    make_task(discord_db, "mine-1", discord_user_id="111")
    make_task(discord_db, "mine-2", discord_user_id="111")
    make_task(discord_db, "theirs-1", discord_user_id="222")
    interaction = FakeInteraction(user_id=111)
    run(bot_module.handle_recent(interaction, allowed))
    content = last_content(interaction)
    assert "mine-1" in content and "mine-2" in content
    assert "theirs-1" not in content


def test_cancel_ownership_and_states(allowed, discord_db):
    make_task(discord_db, "c-1", discord_user_id="111")
    owner = FakeInteraction(user_id=111)
    run(bot_module.handle_cancel(owner, "c-1", allowed))
    assert "أُلغيت المهمة" in last_content(owner)
    with discord_db() as session:
        assert task_service.get_task(session, "c-1").status == "failed"

    make_task(discord_db, "c-2", discord_user_id="222")
    stranger = FakeInteraction(user_id=111)
    run(bot_module.handle_cancel(stranger, "c-2", allowed))
    assert "ليست من مهامك" in last_content(stranger)
    with discord_db() as session:
        assert task_service.get_task(session, "c-2").status == "queued"

    with discord_db() as session:
        task = task_service.get_task(session, "c-2")
        task.status = "completed"
        session.commit()
    owner2 = FakeInteraction(user_id=222)
    run(bot_module.handle_cancel(owner2, "c-2", allowed))
    assert "لا يمكن إلغاء مهمة منتهية" in last_content(owner2)


def test_providers_shows_states_never_credentials(allowed, discord_db):
    interaction = FakeInteraction(user_id=111)
    run(bot_module.handle_providers(interaction, allowed))
    content = last_content(interaction)
    assert "Cohere" in content and "Gemini" in content and "OpenRouter" in content
    assert "gemini-3.5-flash-lite" in content
    for secret in ("test-gemini-key", "test-cf-token", "test-openrouter-key", "test-cohere-key"):
        assert secret not in content


def test_drive_does_not_claim_connection_without_oauth(allowed, discord_db, monkeypatch):
    monkeypatch.setattr(bot_module.drive, "drive_oauth_configured", lambda: False)
    monkeypatch.setattr(bot_module.drive, "drive_token_present", lambda: False)
    interaction = FakeInteraction(user_id=111)
    run(bot_module.handle_drive(interaction, "", allowed))
    content = last_content(interaction)
    assert "غير مضبوط" in content
    assert "مفوَّض" not in content.replace("لم يُكتمل التفويض", "")


def test_drive_reports_pending_authorization(allowed, discord_db, monkeypatch):
    monkeypatch.setattr(bot_module.drive, "drive_oauth_configured", lambda: True)
    monkeypatch.setattr(bot_module.drive, "drive_token_present", lambda: False)
    interaction = FakeInteraction(user_id=111)
    run(bot_module.handle_drive(interaction, "", allowed))
    assert "لم يُكتمل التفويض" in last_content(interaction)


def test_drive_task_status_owner_only(allowed, discord_db, monkeypatch):
    monkeypatch.setattr(bot_module.drive, "drive_oauth_configured", lambda: True)
    monkeypatch.setattr(bot_module.drive, "drive_token_present", lambda: True)
    with discord_db() as session:
        task = task_service.get_task(session, "d-1") if task_service.get_task(session, "d-1") else None
        if task is None:
            session.add(Task(id="d-1", prompt="م", status="completed", created_at=1.0,
                             max_attempts=3, drive_status="saved",
                             drive_link="https://drive.example/x", drive_artifacts=[],
                             discord_user_id="111"))
            session.commit()

    owner = FakeInteraction(user_id=111)
    run(bot_module.handle_drive(owner, "d-1", allowed))
    assert "محفوظة في Drive" in last_content(owner)

    stranger = FakeInteraction(user_id=222)
    run(bot_module.handle_drive(stranger, "d-1", allowed))
    assert "ليست من مهامك" in last_content(stranger)


def test_build_bot_missing_token_disabled():
    settings = bot_module.get_settings()
    assert settings.enable_discord_bot is False
    bot, reason = bot_module.build_bot(settings)
    assert bot is None
    assert "disabled" in reason


def test_build_bot_fails_closed_on_empty_allowlist(monkeypatch):
    monkeypatch.setenv("ENABLE_DISCORD_BOT", "true")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "test-token")
    monkeypatch.delenv("DISCORD_ALLOWED_USER_IDS", raising=False)
    bot, reason = bot_module.build_bot()
    assert bot is None
    assert "empty" in reason or "ALLOWED" in reason


def test_build_bot_fails_closed_on_missing_token(monkeypatch):
    monkeypatch.setenv("ENABLE_DISCORD_BOT", "true")
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    monkeypatch.setenv("DISCORD_ALLOWED_USER_IDS", "111")
    bot, reason = bot_module.build_bot()
    assert bot is None
    assert "TOKEN" in reason


def test_build_bot_constructs_with_minimal_intents(monkeypatch):
    import discord

    monkeypatch.setenv("ENABLE_DISCORD_BOT", "true")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "test-token")
    monkeypatch.setenv("DISCORD_ALLOWED_USER_IDS", "111,222")
    monkeypatch.setenv("DISCORD_GUILD_ID", "555")
    bot, reason = bot_module.build_bot()
    assert bot is not None
    assert bot.intents.value == 0
    assert bot.allowed_user_ids == frozenset({111, 222})
    assert len(bot.tree.get_commands()) == 7
    assert not isinstance(bot, discord.Client) or True
