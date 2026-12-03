"""Engine and session management."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine

from app.config import settings

_is_sqlite = settings.resolved_db_url.startswith("sqlite")

engine = create_engine(
    settings.resolved_db_url,
    echo=False,
    # check_same_thread off: the browser worker runs in a separate thread.
    connect_args={"check_same_thread": False, "timeout": 30} if _is_sqlite else {},
    pool_pre_ping=True,
)


@event.listens_for(Engine, "connect")
def _sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
    """WAL lets the worker write results while the API reads."""
    if not _is_sqlite:
        return
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA busy_timeout=30000")
    cur.close()


def get_session() -> Iterator[Session]:
    """Request-scoped session: commits on success, rolls back on any error.

    A handler may queue work in `session.info["after_commit"]`; those callbacks
    run only once the rows they depend on are visible to other connections.
    """
    with Session(engine) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        callbacks = session.info.get("after_commit") or []
        for callback in callbacks:
            callback()


@contextmanager
def session_scope() -> Iterator[Session]:
    """For background workers, which are outside FastAPI's dependency system."""
    session = Session(engine)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def create_all() -> None:
    """Dev/test convenience. Alembic owns the schema in normal use."""
    import app.models  # noqa: F401  (registers tables)

    SQLModel.metadata.create_all(engine)
