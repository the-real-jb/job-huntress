"""Safe Alembic upgrades and guarded adoption of the pre-Alembic SQLite schema."""

import json
import os
import sqlite3
import stat
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeAlias, cast

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect
from sqlalchemy.engine import Connection

REPO_ROOT = Path(__file__).resolve().parents[2]
LEGACY_BASELINE_REVISION = "0001_legacy_baseline"
LEGACY_TABLES = frozenset({"joblead", "applicationpacketrow", "auditevent", "schemaversion"})
JsonValue: TypeAlias = (
    str | int | float | bool | None | list["JsonValue"] | dict[str, "JsonValue"]
)


class UnknownLegacySchema(RuntimeError):
    """An unversioned database does not exactly match the legacy baseline."""


class LegacyAdoptionUnsupported(RuntimeError):
    """Legacy adoption was requested for a database type that cannot be safely copied."""


class DatabasePermissionsError(RuntimeError):
    """A SQLite path is accessible to users other than its owner."""


class DatabaseIntegrityError(RuntimeError):
    """SQLite reports an integrity problem before a legacy adoption."""


def is_file_backed_sqlite_url(url: str) -> bool:
    """Return whether a URL identifies a SQLite database file, rather than memory."""
    return url.startswith("sqlite:///") and not url.endswith(":memory:")


def _sqlite_database_path(engine: Engine) -> Path | None:
    if engine.dialect.name != "sqlite":
        return None
    database = engine.url.database
    if database is None or database == ":memory:":
        return None
    return Path(database)


def _require_mode(path: Path, expected_mode: int, label: str) -> None:
    if stat.S_IMODE(path.stat().st_mode) != expected_mode:
        raise DatabasePermissionsError(f"SQLite {label} permissions must be {expected_mode:04o}")


def prepare_sqlite_database_path(url: str) -> None:
    """Create a private SQLite directory/database or reject an unsafe existing path."""
    if not is_file_backed_sqlite_url(url):
        return
    database_path = Path(url.removeprefix("sqlite:///"))
    data_dir = database_path.parent
    if data_dir.exists():
        _require_mode(data_dir, 0o700, "data directory")
    else:
        data_dir.mkdir(parents=True, mode=0o700)
        _require_mode(data_dir, 0o700, "data directory")
    if database_path.exists():
        _require_mode(database_path, 0o600, "database")
        return
    file_descriptor = os.open(database_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        os.fchmod(file_descriptor, 0o600)
    finally:
        os.close(file_descriptor)
    _require_mode(database_path, 0o600, "database")


def _alembic_config() -> Config:
    config = Config(str(REPO_ROOT / "alembic.ini"))
    # Runtime migrations use Config.attributes["connection"], never a secret URL.
    config.set_main_option("sqlalchemy.url", "sqlite://")
    return config


def _run_alembic(connection: Connection, revision: str) -> None:
    config = _alembic_config()
    config.attributes["connection"] = connection
    command.upgrade(config, revision)


def _normalize_reflection(value: Any) -> JsonValue:
    if isinstance(value, dict):
        return {str(key): _normalize_reflection(item) for key, item in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        normalized = [_normalize_reflection(item) for item in value]
        return sorted(normalized, key=lambda item: json.dumps(item, sort_keys=True))
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _schema_fingerprint(engine: Engine, tables: frozenset[str]) -> dict[str, JsonValue]:
    inspector = inspect(engine)
    raw = {
        table: {
            "columns": inspector.get_columns(table),
            "pk": inspector.get_pk_constraint(table),
            "indexes": inspector.get_indexes(table),
            "uniques": inspector.get_unique_constraints(table),
            "foreign_keys": inspector.get_foreign_keys(table),
        }
        for table in sorted(tables)
    }
    return cast(dict[str, JsonValue], _normalize_reflection(raw))


def _verify_legacy_schema_fingerprint(engine: Engine) -> None:
    baseline = create_engine("sqlite:///:memory:")
    try:
        with baseline.begin() as connection:
            _run_alembic(connection, LEGACY_BASELINE_REVISION)
        expected = _schema_fingerprint(baseline, LEGACY_TABLES)
    finally:
        baseline.dispose()
    actual = _schema_fingerprint(engine, LEGACY_TABLES)
    if actual != expected:
        raise UnknownLegacySchema("unversioned database does not match the legacy baseline")


def _backup_sqlite_database(engine: Engine) -> None:
    """Create a collision-safe private backup before stamping a legacy database."""
    source_path = _sqlite_database_path(engine)
    if source_path is None:
        return
    backup_name = (
        f"{source_path.name}.pre-alembic-"
        f"{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}-{uuid.uuid4().hex}.bak"
    )
    backup_path = source_path.with_name(backup_name)
    descriptor = os.open(backup_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        os.fchmod(descriptor, 0o600)
    finally:
        os.close(descriptor)
    try:
        _require_mode(backup_path, 0o600, "backup")
        with sqlite3.connect(source_path) as source, sqlite3.connect(backup_path) as destination:
            source.backup(destination)
    except Exception:
        backup_path.unlink(missing_ok=True)
        raise


def upgrade_database(engine: Engine, revision: str = "head") -> None:
    """Upgrade a new database, or safely adopt the exact historical SQLite schema."""
    config = _alembic_config()
    tables = set(inspect(engine).get_table_names())
    has_alembic_version = "alembic_version" in tables
    unversioned = tables - {"alembic_version"}
    needs_adoption = not has_alembic_version and unversioned == LEGACY_TABLES
    if not has_alembic_version and unversioned and not needs_adoption:
        raise UnknownLegacySchema("unversioned database contains unknown tables")
    if needs_adoption:
        if engine.dialect.name != "sqlite":
            raise LegacyAdoptionUnsupported("legacy adoption is supported only for SQLite")
        _verify_legacy_schema_fingerprint(engine)
        with engine.connect() as connection:
            result = connection.exec_driver_sql("PRAGMA integrity_check").scalar_one()
            if result != "ok":
                raise DatabaseIntegrityError("SQLite integrity check failed")
        _backup_sqlite_database(engine)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        if needs_adoption:
            command.stamp(config, LEGACY_BASELINE_REVISION)
        command.upgrade(config, revision)
