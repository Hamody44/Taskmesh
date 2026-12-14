"""Application configuration from environment variables.

All credentials and OAuth settings come from the environment (or the hosting
platform's secret manager). No secret is ever read from the repository.
"""
from __future__ import annotations

import os
from dataclasses import dataclass


class ConfigError(RuntimeError):
    """Raised when the environment configuration is invalid."""


def _get(name: str, default: str = "") -> str:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value


def _get_int(name: str, default: int) -> int:
    raw = _get(name, str(default))
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got: {raw!r}") from exc


def _get_float(name: str, default: float) -> float:
    raw = _get(name, str(default))
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got: {raw!r}") from exc


@dataclass(frozen=True)
class Settings:
    # Roles: Cohere coordinates only; Gemini, Cloudflare, and OpenRouter
    # (free models only) execute only.
    cohere_api_key: str = ""
    cohere_coordinator_model: str = ""

    gemini_api_key: str = ""
    gemini_model: str = ""

    cloudflare_account_id: str = ""
    cloudflare_api_token: str = ""
    cloudflare_model: str = ""

    openrouter_api_key: str = ""
    openrouter_model: str = ""

    custom_llm_base_url: str = ""
    custom_llm_api_key: str = ""
    custom_llm_model: str = ""

    enable_gemini: bool = True
    enable_cloudflare: bool = True
    enable_openrouter: bool = True
    enable_custom: bool = False

    database_url: str = "sqlite:///workshop.db"
    workshop_env: str = "development"

    max_attempts: int = 3
    max_active_tasks: int = 2
    lease_seconds: int = 120
    heartbeat_seconds: int = 30
    poll_seconds: float = 3.0
    retry_base_seconds: float = 10.0
    retry_max_seconds: float = 900.0
    quota_cooldown_seconds: float = 300.0

    drive_root_folder: str = "workshop"
    drive_results_folder: str = "Task Results"
    drive_output_folder_id: str = ""
    drive_client_id: str = ""
    drive_client_secret: str = ""
    drive_redirect_uri: str = ""
    drive_token_file: str = "secrets/google-drive-token.json"
    drive_token_encryption_key: str = ""

    # GitHub connector (read/write repositories). Server-side token only.
    github_token: str = ""
    github_read_max_chars: int = 12000

    # Remote sandbox workers: shared secret for /api/worker/* endpoints.
    # Fail closed: unset/empty token disables the sandbox worker API.
    worker_token: str = ""
    sandbox_lease_seconds: int = 600
    sandbox_run_timeout_seconds: int = 300
    sandbox_max_output_chars: int = 100_000
    sandbox_heartbeat_stale_seconds: int = 120
    sandbox_max_file_bytes: int = 10_485_760
    sandbox_max_files: int = 20

    # Interactive terminal (private owner): the workshop backend proxies shell
    # commands to the ai-sandbox service. SANDBOX_TOKEN stays server-side.
    # The terminal stays inactive until SANDBOX_URL points at ai-sandbox.
    sandbox_url: str = ""
    sandbox_token: str = ""
    enable_interactive_terminal: bool = True

    # AI fast path: ai_only chat messages are executed immediately in the web
    # process instead of waiting for the worker queue. Disable to route every
    # message through the normal worker dispatch cycle.
    enable_ai_fast_path: bool = True

    enable_discord_bot: bool = False
    discord_bot_token: str = ""
    discord_application_id: str = ""
    discord_guild_id: str = ""
    discord_allowed_user_ids: str = ""

    cors_origins: str = "*"
    max_prompt_chars: int = 8000
    max_body_bytes: int = 10 * 1024 * 1024

    # Media Provider layer (image/video generation). Separate from AI provider
    # routing and from sandbox execution. Only provider names and model names
    # live here; credentials stay inside provider adapters, server-side.
    media_image_provider: str = "auto"
    media_video_provider: str = "auto"
    media_image_fallback_provider: str = ""
    media_video_fallback_provider: str = ""
    media_image_model: str = ""
    media_video_model: str = ""
    media_provider_timeout_seconds: int = 120
    media_video_max_duration_seconds: int = 600
    media_max_output_bytes: int = 104_857_600
    media_max_retries: int = 2
    # Server-side directory for media result files (never exposed to clients).
    media_storage_dir: str = "media_storage"

    # Real media providers (optional). Disabled by default so nothing calls
    # external APIs until explicitly enabled. Credentials are the SAME
    # CLOUDFLARE_* / GEMINI_* variables already used by AI routing.
    media_enable_cloudflare: bool = False
    media_enable_gemini: bool = False
    media_cloudflare_image_model: str = "@cf/black-forest-labs/flux-1-schnell"
    media_gemini_image_model: str = "gemini-3.1-flash-image"

    def validate_database(self) -> None:
        """Production deployments must use a persistent database such as PostgreSQL."""
        if self.workshop_env == "production" and self.database_url.strip().lower().startswith("sqlite"):
            raise ConfigError(
                "SQLite is not allowed in production. Set DATABASE_URL to a PostgreSQL URL."
            )

    @staticmethod
    def _flag(name: str, default: str = "true") -> bool:
        return _get(name, default).strip().lower() in ("1", "true", "yes", "on")


def get_settings() -> Settings:
    return Settings(
        cohere_api_key=_get("COHERE_API_KEY"),
        cohere_coordinator_model=_get("COHERE_COORDINATOR_MODEL"),
        gemini_api_key=_get("GEMINI_API_KEY"),
        gemini_model=_get("GEMINI_MODEL"),
        cloudflare_account_id=_get("CLOUDFLARE_ACCOUNT_ID"),
        cloudflare_api_token=_get("CLOUDFLARE_API_TOKEN"),
        cloudflare_model=_get("CLOUDFLARE_MODEL"),
        openrouter_api_key=_get("OPENROUTER_API_KEY"),
        openrouter_model=_get("OPENROUTER_MODEL"),
        custom_llm_base_url=_get("CUSTOM_LLM_BASE_URL"),
        custom_llm_api_key=_get("CUSTOM_LLM_API_KEY"),
        custom_llm_model=_get("CUSTOM_LLM_MODEL"),
        enable_gemini=Settings._flag("ENABLE_GEMINI"),
        enable_cloudflare=Settings._flag("ENABLE_CLOUDFLARE"),
        enable_openrouter=Settings._flag("ENABLE_OPENROUTER"),
        enable_custom=Settings._flag("ENABLE_CUSTOM", "false"),
        database_url=_get("DATABASE_URL", "sqlite:///workshop.db"),
        workshop_env=_get("WORKSHOP_ENV", "development"),
        max_attempts=_get_int("MAX_ATTEMPTS", 3),
        max_active_tasks=_get_int("MAX_ACTIVE_TASKS", 2),
        lease_seconds=_get_int("LEASE_SECONDS", 120),
        heartbeat_seconds=_get_int("HEARTBEAT_SECONDS", 30),
        poll_seconds=_get_float("POLL_SECONDS", 3.0),
        retry_base_seconds=_get_float("RETRY_BASE_SECONDS", 10.0),
        retry_max_seconds=_get_float("RETRY_MAX_SECONDS", 900.0),
        quota_cooldown_seconds=_get_float("QUOTA_COOLDOWN_SECONDS", 300.0),
        drive_root_folder=_get("GOOGLE_DRIVE_ROOT_FOLDER", "workshop"),
        drive_results_folder=_get("GOOGLE_DRIVE_RESULTS_FOLDER", "Task Results"),
        drive_output_folder_id=_get("GOOGLE_DRIVE_OUTPUT_FOLDER_ID"),
        drive_client_id=_get("GOOGLE_DRIVE_CLIENT_ID"),
        drive_client_secret=_get("GOOGLE_DRIVE_CLIENT_SECRET"),
        drive_redirect_uri=_get("GOOGLE_DRIVE_REDIRECT_URI"),
        drive_token_file=_get("GOOGLE_DRIVE_TOKEN_FILE", "secrets/google-drive-token.json"),
        drive_token_encryption_key=_get("WORKSHOP_TOKEN_ENCRYPTION_KEY"),
        github_token=_get("GITHUB_TOKEN"),
        github_read_max_chars=_get_int("GITHUB_READ_MAX_CHARS", 12000),
        worker_token=_get("WORKER_TOKEN"),
        sandbox_lease_seconds=_get_int("SANDBOX_LEASE_SECONDS", 600),
        sandbox_run_timeout_seconds=_get_int("SANDBOX_RUN_TIMEOUT_SECONDS", 300),
        sandbox_max_output_chars=_get_int("SANDBOX_MAX_OUTPUT_CHARS", 100_000),
        sandbox_heartbeat_stale_seconds=_get_int("SANDBOX_HEARTBEAT_STALE_SECONDS", 120),
        sandbox_max_file_bytes=_get_int("SANDBOX_MAX_FILE_BYTES", 10_485_760),
        sandbox_max_files=_get_int("SANDBOX_MAX_FILES", 20),
        sandbox_url=_get("SANDBOX_URL"),
        sandbox_token=_get("SANDBOX_TOKEN"),
        enable_interactive_terminal=Settings._flag("ENABLE_INTERACTIVE_TERMINAL", "true"),
        enable_ai_fast_path=Settings._flag("ENABLE_AI_FAST_PATH", "true"),
        enable_discord_bot=Settings._flag("ENABLE_DISCORD_BOT", "false"),
        discord_bot_token=_get("DISCORD_BOT_TOKEN"),
        discord_application_id=_get("DISCORD_APPLICATION_ID"),
        discord_guild_id=_get("DISCORD_GUILD_ID"),
        discord_allowed_user_ids=_get("DISCORD_ALLOWED_USER_IDS"),
        cors_origins=_get("CORS_ORIGINS", "*"),
        max_prompt_chars=_get_int("MAX_PROMPT_CHARS", 8000),
        max_body_bytes=_get_int("MAX_BODY_BYTES", 10 * 1024 * 1024),
        media_image_provider=_get("MEDIA_IMAGE_PROVIDER", "auto"),
        media_video_provider=_get("MEDIA_VIDEO_PROVIDER", "auto"),
        media_image_fallback_provider=_get("MEDIA_IMAGE_FALLBACK_PROVIDER"),
        media_video_fallback_provider=_get("MEDIA_VIDEO_FALLBACK_PROVIDER"),
        media_image_model=_get("MEDIA_IMAGE_MODEL"),
        media_video_model=_get("MEDIA_VIDEO_MODEL"),
        media_provider_timeout_seconds=_get_int("MEDIA_PROVIDER_TIMEOUT_SECONDS", 120),
        media_video_max_duration_seconds=_get_int("MEDIA_VIDEO_MAX_DURATION_SECONDS", 600),
        media_max_output_bytes=_get_int("MEDIA_MAX_OUTPUT_BYTES", 104_857_600),
        media_max_retries=_get_int("MEDIA_MAX_RETRIES", 2),
        media_storage_dir=_get("MEDIA_STORAGE_DIR", "media_storage"),
        media_enable_cloudflare=Settings._flag("MEDIA_ENABLE_CLOUDFLARE", "false"),
        media_enable_gemini=Settings._flag("MEDIA_ENABLE_GEMINI", "false"),
        media_cloudflare_image_model=_get(
            "MEDIA_CLOUDFLARE_IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell"),
        media_gemini_image_model=_get(
            "MEDIA_GEMINI_IMAGE_MODEL", "gemini-3.1-flash-image"),
    )
