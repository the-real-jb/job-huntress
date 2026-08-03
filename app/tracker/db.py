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

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, create_engine, select

from app.config.settings import Settings
from app.tracker.models import SchemaVersion

CURRENT_SCHEMA_VERSION = 1


def create_engine_for(settings: Settings) -> Engine:
    url = settings.database_url
    if url.startswith("sqlite:///"):
        db_path = Path(url.removeprefix("sqlite:///"))
        db_path.parent.mkdir(parents=True, exist_ok=True)
    return create_engine(url, echo=False)


def init_db(engine: Engine) -> None:
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        if session.exec(select(SchemaVersion)).first() is None:
            session.add(SchemaVersion(id=1, version=CURRENT_SCHEMA_VERSION))
            session.commit()


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
