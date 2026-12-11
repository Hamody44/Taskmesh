"""Deployment entry point for the workshop web service (Codnex "APP PY FILE").

Runs the FastAPI app as an ASGI application with Uvicorn, bound to 0.0.0.0 on
the port supplied by the hosting platform. The default port is 13279, which
must match the Cloudflare Tunnel Published Application Service URL
(http://localhost:13279). PORT overrides the default; CLOUDFLARE_ORIGIN_PORT
is accepted as an alternative.

Set RUN_MIGRATIONS_ON_START=1 to apply Alembic migrations automatically at
startup (useful on hosts without a shell). If frontend/dist exists, the
prebuilt React frontend is served from the same service — no Node.js or npm
is required at runtime.
"""
from __future__ import annotations

import os

import uvicorn

DEFAULT_PORT = 13279


def resolve_port() -> int:
    """PORT wins, then CLOUDFLARE_ORIGIN_PORT, then the 13279 default."""
    raw = os.getenv("PORT", "").strip() or os.getenv("CLOUDFLARE_ORIGIN_PORT", "").strip()
    try:
        return int(raw) if raw else DEFAULT_PORT
    except ValueError:
        return DEFAULT_PORT


def run_migrations() -> None:
    from alembic import command
    from alembic.config import Config

    alembic_ini = os.path.join(os.path.dirname(os.path.abspath(__file__)), "alembic.ini")
    config = Config(alembic_ini)
    command.upgrade(config, "head")


if __name__ == "__main__":
    if os.getenv("RUN_MIGRATIONS_ON_START", "").strip().lower() in ("1", "true", "yes"):
        run_migrations()
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=resolve_port(),
        workers=1,
    )
