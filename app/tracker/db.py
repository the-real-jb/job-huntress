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
from sqlalchemy.pool import ConnectionPoolEntry, PoolProxiedConnection
from sqlmodel import Session, create_engine

from app.config.settings import Settings
from app.tracker.migrations import (
    DatabasePermissionsError,
    PreparedSQLitePath,
    configure_sqlite_connection,
    create_sqlite_connection_creator,
    is_file_backed_sqlite_url,
    prepare_sqlite_database_path,
    upgrade_database,
    validate_prepared_sqlite_path,
)


def _configure_sqlite_connection(
    dbapi_connection: object, _: object, *, file_backed: bool
) -> None:
    if isinstance(dbapi_connection, sqlite3.Connection):
        configure_sqlite_connection(dbapi_connection, file_backed=file_backed)


def _validate_sqlite_checkout(
    _: object,
    connection_record: ConnectionPoolEntry,
    __: PoolProxiedConnection,
    *,
    prepared_path: PreparedSQLitePath,
) -> None:
    try:
        validate_prepared_sqlite_path(prepared_path)
    except DatabasePermissionsError as error:
        connection_record.invalidate(error, soft=False)
        raise


def create_engine_for(settings: Settings) -> Engine:
    url = settings.database_url
    prepared_path = prepare_sqlite_database_path(url)
    if prepared_path is None:
        engine = create_engine(url, echo=False)
    else:
        engine = create_engine(
            url,
            echo=False,
            creator=create_sqlite_connection_creator(url, prepared_path),
        )
    if engine.dialect.name == "sqlite":
        event.listen(
            engine,
            "connect",
            partial(_configure_sqlite_connection, file_backed=is_file_backed_sqlite_url(url)),
        )
        if prepared_path is not None:
            event.listen(
                engine,
                "checkout",
                partial(_validate_sqlite_checkout, prepared_path=prepared_path),
            )
            try:
                with engine.connect():
                    pass
            except Exception:
                engine.dispose()
                raise
    # Stash the already-validated PreparedSQLitePath (or None, for a
    # non-file-backed URL) on the engine itself so `upgrade_database` can
    # thread it through to `_backup_sqlite_database` for legacy adoption
    # without every caller of `init_db`/`upgrade_database` having to pass it
    # explicitly. See `migrations._backup_sqlite_database`'s docstring for
    # why re-deriving the path from the raw URL there is the bug this fixes.
    engine._prepared_sqlite_path = prepared_path  # type: ignore[attr-defined]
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
