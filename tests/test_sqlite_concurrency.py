"""SQLite concurrency tests: the web process must stay responsive while the
worker process writes (WAL mode + busy timeout)."""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import text

from app.db import get_engine, reset_engine_cache


def test_sqlite_engine_uses_wal_and_busy_timeout(tmp_path: Path):
    reset_engine_cache()
    url = f"sqlite:///{tmp_path}/pragma-test.db"
    engine = get_engine(url)
    with engine.connect() as connection:
        mode = connection.execute(text("PRAGMA journal_mode")).scalar()
        busy = connection.execute(text("PRAGMA busy_timeout")).scalar()
    assert mode == "wal"
    assert busy == 15000


def test_reads_proceed_while_writer_holds_a_transaction(tmp_path: Path):
    """In rollback-journal mode a writer blocks readers; with WAL a second
    connection can still read while a write transaction is open."""
    reset_engine_cache()
    url = f"sqlite:///{tmp_path}/wal-concurrency.db"
    get_engine(url)  # registers the WAL pragmas on new connections
    reader_engine = get_engine(url)

    writer_connection = reader_engine.connect()
    writer_connection.execute(text("CREATE TABLE IF NOT EXISTS t (x INTEGER)"))
    writer_connection.execute(text("INSERT INTO t VALUES (1)"))
    writer_connection.commit()
    trans = writer_connection.begin()
    writer_connection.execute(text("INSERT INTO t VALUES (2)"))

    try:
        with reader_engine.connect() as reader:
            value = reader.execute(text("SELECT COUNT(*) FROM t")).scalar()
        assert value == 1
    finally:
        trans.rollback()
        writer_connection.close()
