import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import Connection, make_url
from sqlmodel import SQLModel

import app.tracker.models  # noqa: F401
import app.tracker.recruiter_models  # noqa: F401
from app.tracker.migrations import DatabaseConnectionError

config = context.config

if config.config_file_name is not None:
    # `disable_existing_loggers` defaults to True, which -- because this
    # runs on essentially every `upgrade_database` call, i.e. on nearly
    # every CLI invocation -- would silently set `.disabled = True` on
    # every logger already created anywhere in the process the moment
    # migrations first run, permanently, for the rest of that process's
    # lifetime (`Logger.disabled` is never reset back). `alembic.ini`'s own
    # `[loggers]` section only names `root`, `sqlalchemy`, and `alembic`;
    # every other logger in the application -- including every
    # `logging.getLogger(__name__)` in `app.documents` that this project's
    # LLM-failure WARNING logging (see `app.documents.jd_parser` et al.)
    # depends on -- would otherwise go silently deaf on the very first
    # migration, before enrichment ever runs.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = SQLModel.metadata


def _database_url() -> str:
    database_url = os.getenv("ALEMBIC_DATABASE_URL") or config.get_main_option("sqlalchemy.url")
    if database_url is None:
        raise DatabaseConnectionError("Database URL is not configured")
    return database_url


def run_migrations_offline() -> None:
    """Run migrations without a database connection for Alembic tooling."""
    context.configure(
        url=make_url(_database_url()),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=connection.dialect.name == "sqlite",
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Use the runtime-supplied connection when one is available."""
    supplied_connection = config.attributes.get("connection")
    if supplied_connection is not None:
        _run_migrations(supplied_connection)
        return

    try:
        connectable = create_engine(make_url(_database_url()), poolclass=pool.NullPool)
        connection = connectable.connect()
    except Exception:
        raise DatabaseConnectionError("Database connection failed") from None
    try:
        _run_migrations(connection)
    finally:
        connection.close()
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
