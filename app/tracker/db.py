"""Engine/session management for the tracker's SQLite database.

`session_scope` commits on clean exit and rolls back on exception, but the
`JobRepository` methods each commit their own change immediately (see
`repository.py`). That is deliberate, not an oversight: it makes every
write durable the instant it happens, so an `add_audit` call that
succeeds before a *later* statement in the same `with session_scope(...)`
block raises stays committed -- the audit trail records what actually
happened, not just what happened in a transaction that ultimately
succeeded end-to-end. `session_scope`'s own commit/rollback then only
governs whatever (if anything) was added to the session directly, without
going through a repository method that already committed it.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial

from sqlalchemy import Engine, event
from sqlmodel import Session, create_engine

from app.config.settings import Settings
from app.tracker.migrations import (
    configure_sqlite_connection,
    is_file_backed_sqlite_url,
    prepare_sqlite_database_path,
    upgrade_database,
    verify_sqlite_database_identity,
)


def _configure_sqlite_connection(
    dbapi_connection: object, _: object, *, file_backed: bool
) -> None:
    if isinstance(dbapi_connection, sqlite3.Connection):
        configure_sqlite_connection(dbapi_connection, file_backed=file_backed)


def create_engine_for(settings: Settings) -> Engine:
    url = settings.database_url
    expected_identity = prepare_sqlite_database_path(url)
    engine = create_engine(url, echo=False)
    if engine.dialect.name == "sqlite":
        event.listen(
            engine,
            "connect",
            partial(_configure_sqlite_connection, file_backed=is_file_backed_sqlite_url(url)),
        )
        if expected_identity is not None:
            try:
                with engine.connect():
                    verify_sqlite_database_identity(url, expected_identity)
            except Exception:
                engine.dispose()
                raise
    return engine


def init_db(engine: Engine) -> None:
    upgrade_database(engine)


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
