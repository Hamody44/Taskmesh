"""Discord bot: private slash-command control interface over the Gateway.

Outbound Gateway connection only — no webhook, domain, or public HTTP
callback. Started as an asyncio background task inside the existing FastAPI
lifespan when ENABLE_DISCORD_BOT=true (compatible with the external Codnex
Bootstrap, which already starts main.py).

Privacy and access control:
- Every command is restricted to DISCORD_ALLOWED_USER_IDS; a missing or empty
  list fails closed (nobody may operate the bot).
- Tasks submitted through Discord carry the requester's Discord user ID and
  are visible/cancellable only by them. Web tasks are never visible here.
- Replies are ephemeral with allowed mentions disabled; results longer than
  Discord's message limit are sent as private text attachments.
- No shell/eval/file access, no secrets in replies or logs; prompts and
  results are never logged.

Provider roles are unchanged: Cohere coordinates; Gemini, Cloudflare, and
OpenRouter (:free allowlist only) execute. Discord submissions enter the same
queue, reservations, retries, cooldowns, Drive flow, and database as web
submissions — via the existing task service, never duplicated here.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
from typing import Any

from . import drive, tasks as task_service
from .allowlist import enabled_executors
from .config import Settings, get_settings
from .tasks import get_session_factory_any

MAX_MESSAGE_LENGTH = 1900
RECENT_LIMIT = 5

STATUS_LABELS = {
    "queued": "في الانتظار",
    "running": "قيد التنفيذ",
    "retry_wait": "بانتظار إعادة المحاولة",
    "completed": "مكتملة",
    "failed": "فاشلة",
}

EXECUTOR_LABELS = {
    "gemini": "Gemini",
    "cloudflare": "Cloudflare",
    "openrouter": "OpenRouter",
}

DRIVE_STATUS_LABELS = {
    "not_ready": "غير جاهزة للحفظ",
    "pending": "بانتظار الحفظ في Drive",
    "saved": "محفوظة في Drive",
    "error": "فشل الحفظ في Drive",
}

HELP_TEXT = """**أوامر ورشة (workshop) — خاصة بك فقط**
- `/submit prompt:` — إرسال مهمة جديدة إلى نفس طابور الموقع؛ ستحصل على معرّف المهمة فورًا.
- `/status task_id:` — حالة المهمة والمنفّذ وعدد المحاولات والنتيجة عند توفرها.
- `/recent` — أحدث مهامك.
- `/cancel task_id:` — إلغاء مهمة قابلة للإلغاء (تلك التي يسمحها التطبيق نفسه).
- `/providers` — حالة المزوّدين (مفعّل/مضبوط/تبريد) دون أي بيانات اعتماد.
- `/drive task_id:` — حالة إعداد Google Drive وحالة حفظ المهمة في Drive.
كل الردود خاصة (Ephemeral). لا يمكن لأحد رؤية مهامك أو نتائجك غيرك."""


def parse_allowed_user_ids(raw: str | None) -> frozenset[int]:
    """Parse the comma-separated allowlist; empty/missing fails closed."""
    if not raw:
        return frozenset()
    allowed: set[int] = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit():
            allowed.add(int(part))
    return frozenset(allowed)


def is_allowed(user_id: int, allowed: frozenset[int]) -> bool:
    """Fail closed: an empty allowlist allows nobody."""
    return user_id in allowed if allowed else False


def _truncate(text: str, limit: int = MAX_MESSAGE_LENGTH) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _session_factory():
    return get_session_factory_any()


async def _run_blocking(function, *args):
    return await asyncio.to_thread(function, *args)


def _ephemeral_send_kwargs(**extra: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"ephemeral": True}
    try:
        import discord

        kwargs["allowed_mentions"] = discord.AllowedMentions.none()
    except ImportError:
        pass
    kwargs.update(extra)
    return kwargs


async def deny_unauthorized(interaction: Any) -> None:
    await interaction.response.send_message(
        _truncate("غير مصرح لك باستخدام هذا البوت."),
        **_ephemeral_send_kwargs(),
    )


async def handle_help(interaction: Any, allowed: frozenset[int]) -> None:
    if not is_allowed(getattr(interaction.user, "id", 0), allowed):
        await deny_unauthorized(interaction)
        return
    await interaction.response.send_message(HELP_TEXT, **_ephemeral_send_kwargs())


async def handle_submit(interaction: Any, prompt: str, allowed: frozenset[int]) -> None:
    if not is_allowed(getattr(interaction.user, "id", 0), allowed):
        await deny_unauthorized(interaction)
        return
    prompt = (prompt or "").strip()
    if not prompt:
        await interaction.response.send_message(
            _truncate("نص المهمة مطلوب."), **_ephemeral_send_kwargs()
        )
        return
    settings = get_settings()
    if len(prompt) > settings.max_prompt_chars:
        await interaction.response.send_message(
            _truncate(f"المهمة أطول من الحد المسموح ({settings.max_prompt_chars} حرفًا)."),
            **_ephemeral_send_kwargs(),
        )
        return

    # The coordinator call is blocking (sync HTTP) — keep the loop responsive.
    await interaction.response.defer(ephemeral=True)
    user_id = str(interaction.user.id)

    def create() -> str:
        with _session_factory()() as session:
            task = task_service.create_task(session, prompt, discord_user_id=user_id)
            session.commit()
            return task.id

    try:
        task_id = await _run_blocking(create)
    except Exception:
        await interaction.followup.send(
            _truncate("تعذّر إنشاء المهمة؛ حاول لاحقًا."), **_ephemeral_send_kwargs()
        )
        return

    await interaction.followup.send(
        _truncate(f"أُرسلت المهمة إلى الطابور.\nمعرّف المهمة: `{task_id}`\nالحالة: في الانتظار"),
        **_ephemeral_send_kwargs(),
    )


def _format_status(task: Any) -> str:
    lines = [
        f"المعرّف: `{task.id}`",
        f"الحالة: {STATUS_LABELS.get(task.status, task.status)}",
        f"المنفّذ: {EXECUTOR_LABELS.get(task.executor or '', task.executor) or 'لم يُحدَّد'}",
        f"المحاولات: {task.attempt_count}/{task.max_attempts}",
    ]
    if task.error:
        lines.append(f"الخطأ: {_truncate(task.error, 300)}")
    if task.result:
        lines.append("النتيجة: موجودة (انظر المرفق أدناه إن كانت طويلة)")
    if task.drive_status == "saved" and task.drive_link:
        lines.append(f"Drive: {task.drive_link}")
    return "\n".join(lines)


def _result_attachment(task: Any):
    import discord

    buffer = io.BytesIO(task.result.encode("utf-8"))
    return discord.File(buffer, filename=f"task-{task.id}-result.txt")


async def handle_status(interaction: Any, task_id: str, allowed: frozenset[int]) -> None:
    if not is_allowed(getattr(interaction.user, "id", 0), allowed):
        await deny_unauthorized(interaction)
        return

    def load() -> tuple[str, str | None] | None:
        with _session_factory()() as session:
            task = task_service.get_task_for_discord_user(
                session, (task_id or "").strip(), str(interaction.user.id)
            )
            if task is None:
                return None
            return _format_status(task), task.result

    loaded = await _run_blocking(load)
    if loaded is None:
        await interaction.response.send_message(
            _truncate("لم تُعرف المهمة أو أنها ليست من مهامك."),
            **_ephemeral_send_kwargs(),
        )
        return
    summary, result = loaded
    if result and len(result) > MAX_MESSAGE_LENGTH:
        await interaction.response.send_message(
            _truncate(summary + "\n\nالنتيجة طويلة؛ أُرفقت كملف خاص."),
            file=_result_attachment_of(result, task_id),
            **_ephemeral_send_kwargs(),
        )
        return
    text = summary + (f"\n\nالنتيجة:\n{result}" if result else "")
    await interaction.response.send_message(_truncate(text), **_ephemeral_send_kwargs())


def _result_attachment_of(result: str, task_id: str):
    import discord

    buffer = io.BytesIO(result.encode("utf-8"))
    return discord.File(buffer, filename=f"task-{task_id}-result.txt")


async def handle_recent(interaction: Any, allowed: frozenset[int]) -> None:
    if not is_allowed(getattr(interaction.user, "id", 0), allowed):
        await deny_unauthorized(interaction)
        return

    def load() -> list[Any]:
        with _session_factory()() as session:
            return task_service.list_tasks(
                session, limit=RECENT_LIMIT, discord_user_id=str(interaction.user.id)
            )

    tasks = await _run_blocking(load)
    if not tasks:
        await interaction.response.send_message(
            _truncate("لا توجد مهام لديك بعد."), **_ephemeral_send_kwargs()
        )
        return
    lines = []
    for task in tasks:
        prompt = task.prompt.replace("\n", " ")
        lines.append(
            f"- `{task.id}` — {STATUS_LABELS.get(task.status, task.status)}"
            f" — {prompt[:60]}{'…' if len(prompt) > 60 else ''}"
        )
    await interaction.response.send_message(
        _truncate("أحدث مهامك:\n" + "\n".join(lines)), **_ephemeral_send_kwargs()
    )


async def handle_cancel(interaction: Any, task_id: str, allowed: frozenset[int]) -> None:
    if not is_allowed(getattr(interaction.user, "id", 0), allowed):
        await deny_unauthorized(interaction)
        return

    def cancel():
        with _session_factory()() as session:
            try:
                task = task_service.cancel_task(
                    session, (task_id or "").strip(), discord_user_id=str(interaction.user.id)
                )
                session.commit()
                return task, None
            except ValueError as exc:
                return None, str(exc)

    task, error = await _run_blocking(cancel)
    if task is not None:
        await interaction.response.send_message(
            _truncate(f"أُلغيت المهمة `{task.id}` وسيُفرج عن أي حجز."),
            **_ephemeral_send_kwargs(),
        )
        return
    if error == "terminal":
        await interaction.response.send_message(
            _truncate("لا يمكن إلغاء مهمة منتهية."), **_ephemeral_send_kwargs()
        )
    elif error == "running":
        await interaction.response.send_message(
            _truncate("المهمة قيد التنفيذ الآن؛ يُفرج عن حجزها عند انتهاء المحاولة أو انتهاء مهلة الحجز."),
            **_ephemeral_send_kwargs(),
        )
    else:
        await interaction.response.send_message(
            _truncate("لم تُعرف المهمة أو أنها ليست من مهامك."),
            **_ephemeral_send_kwargs(),
        )


async def handle_providers(interaction: Any, allowed: frozenset[int]) -> None:
    if not is_allowed(getattr(interaction.user, "id", 0), allowed):
        await deny_unauthorized(interaction)
        return
    settings = get_settings()

    def load() -> dict[str, float]:
        with _session_factory()() as session:
            return task_service.active_cooldowns(session)

    cooldowns = await _run_blocking(load)
    lines = ["المنسّق: Cohere — " + ("مضبوط" if settings.cohere_api_key else "غير مضبوط (بديل حتمي)")]
    pool = {
        "gemini": (settings.enable_gemini, bool(settings.gemini_api_key), settings.gemini_model),
        "cloudflare": (
            settings.enable_cloudflare,
            bool(settings.cloudflare_api_token),
            settings.cloudflare_model,
        ),
        "openrouter": (
            settings.enable_openrouter,
            bool(settings.openrouter_api_key),
            settings.openrouter_model,
        ),
    }
    for name, (enabled, configured, model) in pool.items():
        state = "مفعّل" if enabled else "معطّل"
        config_state = "مضبوط" if configured else "غير مضبوط"
        line = f"{EXECUTOR_LABELS[name]}: {state}، {config_state}"
        if model:
            line += f" — النموذج: `{model}`"
        if name in cooldowns:
            line += " — في تبريد بسبب حد الحصة"
        lines.append(line)
    lines.append("الأدوار: Cohere يوجّه فقط؛ المنفّذون الثلاثة أعلاه ينفّذون.")
    await interaction.response.send_message(_truncate("\n".join(lines)), **_ephemeral_send_kwargs())


async def handle_drive(interaction: Any, task_id: str, allowed: frozenset[int]) -> None:
    if not is_allowed(getattr(interaction.user, "id", 0), allowed):
        await deny_unauthorized(interaction)
        return
    settings = get_settings()
    configured = drive.drive_oauth_configured()
    authorized = drive.drive_token_present()
    if not configured:
        drive_line = (
            "Google Drive: غير مضبوط ( OAuth Web يتطلب GOOGLE_DRIVE_CLIENT_ID/SECRET/REDIRECT_URI؛"
            " وقد يحتاج نطاق موقع لاحقًا)."
        )
    elif not authorized:
        drive_line = "Google Drive: مضبوط لكن **لم يُكتمل التفويض بعد** — ابدأ من واجهة الموقع («ربط Google Drive»)."
    else:
        drive_line = "Google Drive: مضبوط ومفوَّض."
    lines = [drive_line]

    if (task_id or "").strip():
        def load() -> Any:
            with _session_factory()() as session:
                task = task_service.get_task_for_discord_user(
                    session, task_id.strip(), str(interaction.user.id)
                )
                if task is None:
                    return None
                return (
                    f"حالة حفظ المهمة `{task.id}` في Drive: "
                    f"{DRIVE_STATUS_LABELS.get(task.drive_status, task.drive_status)}"
                ) + (f"\nالرابط: {task.drive_link}" if task.drive_link else "")

        task_line = await _run_blocking(load)
        if task_line is None:
            lines.append("لم تُعرف المهمة أو أنها ليست من مهامك.")
        else:
            lines.append(task_line)
    await interaction.response.send_message(_truncate("\n".join(lines)), **_ephemeral_send_kwargs())


def build_bot(settings: Settings | None = None):
    """Build the bot, or return (None, reason) when it must not run.

    Fails closed when the token is missing or DISCORD_ALLOWED_USER_IDS is
    empty: no user may operate the bot.
    """
    settings = settings or get_settings()
    if not settings.enable_discord_bot:
        return None, "Discord bot disabled (ENABLE_DISCORD_BOT != true)."
    if not settings.discord_bot_token:
        return None, "Discord bot not started: DISCORD_BOT_TOKEN is not set."
    allowed = parse_allowed_user_ids(settings.discord_allowed_user_ids)
    if not allowed:
        return None, "Discord bot not started: DISCORD_ALLOWED_USER_IDS is empty (fail closed)."

    import discord
    from discord import app_commands
    from discord.ext import commands

    intents = discord.Intents.none()
    bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)
    bot.allowed_user_ids = allowed
    bot.guild_id = settings.discord_guild_id.strip() if settings.discord_guild_id else ""

    @bot.event
    async def on_ready() -> None:
        print("workshop discord bot connected.")

    @bot.tree.command(name="help", description="شرح أوامر ورشة")
    async def help_command(interaction: discord.Interaction) -> None:
        await handle_help(interaction, bot.allowed_user_ids)

    @bot.tree.command(name="submit", description="إرسال مهمة جديدة إلى طابور ورشة")
    @app_commands.describe(prompt="نص المهمة")
    async def submit_command(interaction: discord.Interaction, prompt: str) -> None:
        await handle_submit(interaction, prompt, bot.allowed_user_ids)

    @bot.tree.command(name="status", description="حالة مهمة")
    @app_commands.describe(task_id="معرّف المهمة")
    async def status_command(interaction: discord.Interaction, task_id: str) -> None:
        await handle_status(interaction, task_id, bot.allowed_user_ids)

    @bot.tree.command(name="recent", description="أحدث مهامك")
    async def recent_command(interaction: discord.Interaction) -> None:
        await handle_recent(interaction, bot.allowed_user_ids)

    @bot.tree.command(name="cancel", description="إلغاء مهمة قابلة للإلغاء")
    @app_commands.describe(task_id="معرّف المهمة")
    async def cancel_command(interaction: discord.Interaction, task_id: str) -> None:
        await handle_cancel(interaction, task_id, bot.allowed_user_ids)

    @bot.tree.command(name="providers", description="حالة مزوّدي التنفيذ")
    async def providers_command(interaction: discord.Interaction) -> None:
        await handle_providers(interaction, bot.allowed_user_ids)

    @bot.tree.command(name="drive", description="حالة Google Drive وحفظ المهام")
    @app_commands.describe(task_id="معرّف المهمة (اختياري)")
    async def drive_command(interaction: discord.Interaction, task_id: str | None = None) -> None:
        await handle_drive(interaction, task_id or "", bot.allowed_user_ids)

    @bot.tree.error
    async def on_app_command_error(interaction: discord.Interaction, error: Exception) -> None:
        print(f"workshop discord command error: {type(error).__name__}")
        with contextlib.suppress(Exception):
            if interaction.response.is_done():
                await interaction.followup.send(
                    _truncate("حدث خطأ أثناء تنفيذ الأمر."), **_ephemeral_send_kwargs()
                )
            else:
                await interaction.response.send_message(
                    _truncate("حدث خطأ أثناء تنفيذ الأمر."), **_ephemeral_send_kwargs()
                )

    async def setup_hook() -> None:
        if bot.guild_id:
            guild = discord.Object(id=int(bot.guild_id))
            bot.tree.copy_global_to(guild=guild)
            await bot.tree.sync(guild=guild)
        else:
            await bot.tree.sync()

    bot.setup_hook = setup_hook

    return bot, "ok"


async def _run_bot(bot: Any, token: str) -> None:
    import discord

    try:
        await bot.start(token)
    except discord.errors.LoginFailure:
        print("workshop discord bot: invalid token; bot stopped.")
    except asyncio.CancelledError:
        with contextlib.suppress(Exception):
            await bot.close()
        raise
    except Exception as exc:
        print(f"workshop discord bot stopped: {type(exc).__name__}")


async def start_discord_bot(settings: Settings | None = None) -> asyncio.Task | None:
    """Start the Gateway client as a background task, or return None."""
    bot, reason = build_bot(settings)
    if bot is None:
        print(f"workshop: {reason}")
        return None
    settings = settings or get_settings()
    task = asyncio.create_task(_run_bot(bot, settings.discord_bot_token))
    task.bot_instance = bot
    return task


async def stop_discord_bot(task: asyncio.Task | None) -> None:
    if task is None or task.done():
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
