"""lib.api.db: the shared SQLite engine."""

import sqlite3
import threading
import time

from sqlalchemy import text

from lib.api import db


def test_a_write_waits_out_another_process_holding_the_lock(
    mocked_root_dir, monkeypatch
):
    """A writer that holds the lock for longer than Python's default 5s, as
    one worker's save did to another's on 2026-12-02, delays a write through
    the engine instead of failing it with "database is locked"."""
    monkeypatch.setattr(db.env, 'SQLLITE_DIR', '')
    monkeypatch.setattr(db, '_engine', None)
    engine = db.get_engine()
    with engine.begin() as connection:
        connection.execute(text('CREATE TABLE probe (n INTEGER)'))

    other = sqlite3.connect(engine.url.database, check_same_thread=False)
    other.execute('BEGIN IMMEDIATE')  # takes the write lock
    other.execute('INSERT INTO probe VALUES (1)')
    held_s = 6
    release = threading.Timer(held_s, other.commit)
    release.start()
    try:
        started = time.monotonic()
        with engine.begin() as connection:
            connection.execute(text('INSERT INTO probe VALUES (2)'))
        waited = time.monotonic() - started
    finally:
        release.join()
        other.close()

    assert waited >= held_s - 1
    with engine.connect() as connection:
        assert connection.execute(text('SELECT count(*) FROM probe')).scalar() == 2
