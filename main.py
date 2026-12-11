"""Deployment entry point for the workshop web service (Codnex "APP PY FILE").

Runs the FastAPI app as an ASGI application with Uvicorn, bound to 0.0.0.0 on
the port supplied by the hosting platform (PORT environment variable).

Set RUN_MIGRATIONS_ON_START=1 to apply Alembic migrations automatically at
startup (useful on hosts without a shell). If frontend/dist exists, the built
React frontend is served from the same service.
"""
from __future__ import annotations

import os

import uvicorn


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
        port=int(os.getenv("PORT", "8000")),
        workers=1,
    )
