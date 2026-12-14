"""Database engine and session management.

Production uses PostgreSQL through DATABASE_URL. SQLite is supported for local
development only and is rejected in production (see app.config).
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings

_engine: Engine | None = None
_session_factory: sessionmaker | None = None


def get_engine(database_url: str | None = None) -> Engine:
    global _engine
    url = database_url or get_settings().database_url
    if database_url is None and _engine is not None:
        return _engine
    connect_args: dict[str, Any] = {}
    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    engine = create_engine(url, pool_pre_ping=True, connect_args=connect_args)
    if url.startswith("sqlite"):
        register_sqlite_pragmas(engine)
    if database_url is None:
        _engine = engine
    return engine


def register_sqlite_pragmas(engine: Engine) -> None:
    """Keep the site responsive while the worker process writes.

    The web process and the background worker share the SQLite file. In the
    default rollback-journal mode a writer blocks every reader, so task
    submissions made the API (and with it the frontend) stall for seconds.
    WAL lets readers proceed during writes; busy_timeout makes the rare
    writer-writer contention wait instead of erroring.
    """

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=15000")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()


def get_session_factory(database_url: str | None = None) -> sessionmaker:
    global _session_factory
    url = database_url or get_settings().database_url
    if database_url is None and _session_factory is not None:
        return _session_factory
    factory = sessionmaker(bind=get_engine(url), expire_on_commit=False, autoflush=False)
    if database_url is None:
        _session_factory = factory
    return factory


def reset_engine_cache() -> None:
    global _engine, _session_factory
    _engine = None
    _session_factory = None


@contextmanager
def session_scope(database_url: str | None = None) -> Iterator[Session]:
    """Provide a transactional session scope."""
    factory = get_session_factory(database_url)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_session() -> Iterator[Session]:
    """FastAPI dependency yielding a request-scoped session."""
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db() -> None:
    """Create tables and seed rotation state. Production should instead run
    alembic migrations (and the state rows are also seeded lazily and safely
    by the reservation logic)."""
    import sqlalchemy
    from .models import Base

    settings = get_settings()
    settings.validate_database()
    engine = get_engine()
    Base.metadata.create_all(engine)

    # create_all never adds columns to existing tables; make sure columns
    # introduced after the first deploy exist (safe, additive, idempotent).
    missing = {
        "plans": [("approvals_created", "BOOLEAN")],
        "tasks": [
            ("conversation_id", "VARCHAR(36)"),
            ("requested_provider", "VARCHAR(20)"),
            ("execution_mode", "VARCHAR(20)"),
            ("plan_id", "VARCHAR(36)"),
            ("recovery_state", "VARCHAR(24)"),
            ("recovery_request_id", "VARCHAR(80)"),
        ],
        "sandbox_jobs": [("partial_output", "TEXT"), ("progress_seq", "INTEGER"),
                         ("media_artifact_ids", "JSON")],
        "messages": [("request_id", "VARCHAR(80)")],
    }
    inspector = sqlalchemy.inspect(engine)
    with engine.begin() as connection:
        for table, columns in missing.items():
            present = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in columns:
                if name not in present:
                    connection.execute(sqlalchemy.text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
        connection.execute(sqlalchemy.text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_messages_conversation_request "
            "ON messages (conversation_id, request_id)"
        ))

    from .tasks import ensure_state_rows

    with session_scope() as session:
        ensure_state_rows(session)
