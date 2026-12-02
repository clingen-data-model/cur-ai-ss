from contextlib import contextmanager
from pathlib import Path
from sqlite3 import Connection as SQLite3Connection
from typing import Generator, Optional

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from lib.core.environment import env


@event.listens_for(Engine, 'connect')
def set_sqlite_pragma(dbapi_connection: object, connection_record: object) -> None:
    if isinstance(dbapi_connection, SQLite3Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute('PRAGMA foreign_keys=ON')
        cursor.close()


# Seconds a connection waits for another's write lock before raising "database
# is locked". SQLite allows one writer at a time, and the API and every worker
# process share the file; Python's default of 5s failed a task's save on
# 2026-12-02, when four workers were writing at once during a batch re-run.
LOCK_TIMEOUT_S = 30

_engine: Optional[Engine] = None
_session_factory: Optional[sessionmaker] = (
    None  # a Session factory that is local to this application/process
)


def get_engine() -> Engine:
    """Return a singleton Engine."""
    global _engine
    if _engine is None:
        Path(env.sqlite_dir).mkdir(parents=True, exist_ok=True)
        _engine = create_engine(
            f'sqlite:///{env.sqlite_dir}/app.db',
            connect_args={'check_same_thread': False, 'timeout': LOCK_TIMEOUT_S},
            pool_pre_ping=True,
        )
    return _engine


def get_sessionmaker() -> sessionmaker:
    """Return a singleton SQLAlchemy sessionmaker."""
    global _session_factory
    if _session_factory is None:
        engine = get_engine()
        _session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    return _session_factory


# Note: A generator, and not a context manager is required here.
# Adding @contextmanager here, for use in non-FastAPI code, breaks the path functions.
def get_session() -> Generator[Session, None, None]:
    """Yield a SQLAlchemy Session. Use as a context manager with FastAPI dependencies."""
    session_local = get_sessionmaker()
    session: Session = session_local()
    try:
        yield session
        session.commit()
    except:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    session_local = get_sessionmaker()
    session: Session = session_local()
    try:
        yield session
        session.commit()  # commit after normal exit
    except:
        session.rollback()
        raise
    finally:
        session.close()
