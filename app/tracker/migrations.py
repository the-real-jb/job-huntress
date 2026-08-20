"""Safe Alembic upgrades and guarded adoption of the pre-Alembic SQLite schema."""

import errno
import json
import os
import sqlite3
import stat
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar, TypeAlias, cast

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect
from sqlalchemy.engine import URL, Connection, make_url

from app.config.paths import REPO_ROOT

LEGACY_BASELINE_REVISION = "0001_legacy_baseline"
LEGACY_TABLES = frozenset({"joblead", "applicationpacketrow", "auditevent", "schemaversion"})
JsonValue: TypeAlias = (
    str | int | float | bool | None | list["JsonValue"] | dict[str, "JsonValue"]
)
FileIdentity: TypeAlias = tuple[int, int]


@dataclass(frozen=True)
class PreparedSQLitePath:
    """Stable identities captured before SQLAlchemy is allowed to open SQLite."""

    database_path: Path
    directory_identity: FileIdentity
    database_identity: FileIdentity


class DatabaseSetupError(RuntimeError):
    """Base for deliberate setup failures with a value-free CLI diagnostic."""

    code: ClassVar[str] = "database_setup"
    safe_message: ClassVar[str] = "Database setup failed."

    @property
    def safe_diagnostic(self) -> str:
        return f"Database setup failed [{self.code}]: {self.safe_message}"


class UnknownLegacySchema(DatabaseSetupError):
    """An unversioned database does not exactly match the legacy baseline."""

    code = "database_schema_unknown"
    safe_message = "Database schema is not recognized; no changes were made."


class LegacyAdoptionUnsupported(DatabaseSetupError):
    """The requested database dialect is outside the SQLite migration boundary."""

    code = "database_backend_unsupported"
    safe_message = "This database backend is not supported."


class DatabasePermissionsError(DatabaseSetupError):
    """A SQLite path is unsafe or accessible to users other than its owner."""

    code = "database_permissions"
    safe_message = "SQLite data path failed safety checks."


class DatabaseIntegrityError(DatabaseSetupError):
    """SQLite reports an integrity problem before a legacy adoption."""

    code = "database_integrity"
    safe_message = "SQLite integrity checks failed; no migration was applied."


class DatabasePragmaError(DatabaseSetupError):
    """SQLite could not enforce a required connection-safety setting."""

    code = "database_safety_configuration"
    safe_message = "SQLite safety settings could not be applied."


class DatabaseConnectionError(DatabaseSetupError):
    """A database connection failed without exposing its URL or credentials."""

    code = "database_connection"
    safe_message = "Database connection could not be established."


class DatabaseMigrationError(DatabaseSetupError):
    """Alembic could not complete a requested database migration."""

    code = "database_migration"
    safe_message = "Database migration failed."


def _parsed_url(url: str) -> URL:
    try:
        return make_url(url)
    except Exception:
        raise DatabaseConnectionError("Database URL is invalid") from None


def _file_backed_sqlite_path(url: str | URL) -> Path | None:
    parsed = _parsed_url(url) if isinstance(url, str) else url
    if parsed.get_backend_name() != "sqlite":
        return None
    database = parsed.database
    if database is None or database in {"", ":memory:"}:
        return None
    if database.startswith("file::memory:") or parsed.query.get("mode") == "memory":
        return None
    return Path(database)


def is_file_backed_sqlite_url(url: str) -> bool:
    """Return whether SQLAlchemy parses the URL as a file-backed SQLite database."""
    return _file_backed_sqlite_path(url) is not None


def _sqlite_database_path(engine: Engine) -> Path | None:
    if engine.dialect.name != "sqlite":
        return None
    return _file_backed_sqlite_path(engine.url)


def _safe_open_flags(*, directory: bool = False) -> int:
    flags = os.O_RDONLY
    if directory:
        flags |= getattr(os, "O_DIRECTORY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    return flags


def _verify_descriptor(
    descriptor: int, expected_mode: int, label: str, *, directory: bool
) -> FileIdentity:
    """Validate an already-open descriptor and self-heal a wrong-but-owned mode.

    Order matters: type, then ownership, then mode. Ownership is confirmed
    *before* any chmod so a directory or file belonging to someone else is
    never modified -- it is only ever refused. Self-healing operates on the
    descriptor itself (``os.fchmod``), never on a path string, so it stays
    immune to the path being swapped out from under us between check and use.
    """
    metadata = os.fstat(descriptor)
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected_type(metadata.st_mode):
        raise DatabasePermissionsError(f"SQLite {label} must not be a symlink or special file")
    if hasattr(os, "getuid") and metadata.st_uid != os.getuid():
        raise DatabasePermissionsError(f"SQLite {label} must be owned by the current user")
    if stat.S_IMODE(metadata.st_mode) != expected_mode:
        os.fchmod(descriptor, expected_mode)
        metadata = os.fstat(descriptor)
        if stat.S_IMODE(metadata.st_mode) != expected_mode:
            raise DatabasePermissionsError(
                f"SQLite {label} permissions could not be secured to {expected_mode:04o}"
            )
    return metadata.st_dev, metadata.st_ino


def _raise_if_symlink(name: str, *, directory_fd: int, label: str) -> None:
    try:
        metadata = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    if stat.S_ISLNK(metadata.st_mode):
        raise DatabasePermissionsError(f"SQLite {label} must not be a symlink")


def _open_data_directory(path: Path, *, create: bool) -> int:
    """Open a directory by components without following symlinks."""
    if path.is_absolute():
        descriptor = os.open("/", _safe_open_flags(directory=True))
        parts = path.parts[1:]
    else:
        descriptor = os.open(".", _safe_open_flags(directory=True))
        parts = path.parts
    try:
        for position, part in enumerate(parts):
            if part in {"", "."}:
                continue
            if part == "..":
                raise DatabasePermissionsError("SQLite data directory cannot contain '..'")
            is_final = position == len(parts) - 1
            if create:
                with suppress(FileExistsError):
                    os.mkdir(part, 0o700, dir_fd=descriptor)
            _raise_if_symlink(part, directory_fd=descriptor, label="data directory")
            try:
                next_descriptor = os.open(
                    part, _safe_open_flags(directory=True), dir_fd=descriptor
                )
            except OSError as error:
                if error.errno in {errno.ELOOP, errno.ENOTDIR}:
                    raise DatabasePermissionsError(
                        "SQLite data directory must not contain symlinks"
                    ) from None
                raise
            os.close(descriptor)
            descriptor = next_descriptor
            if is_final:
                _verify_descriptor(descriptor, 0o700, "data directory", directory=True)
        if not parts:
            _verify_descriptor(descriptor, 0o700, "data directory", directory=True)
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def _open_database_file(directory_fd: int, name: str) -> tuple[int, FileIdentity]:
    if name in {"", ".", ".."} or Path(name).name != name:
        raise DatabasePermissionsError("SQLite database path is invalid")
    _raise_if_symlink(name, directory_fd=directory_fd, label="database")
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(name, flags, dir_fd=directory_fd)
    except FileNotFoundError:
        descriptor = os.open(
            name,
            flags | os.O_CREAT | os.O_EXCL,
            0o600,
            dir_fd=directory_fd,
        )
        os.fchmod(descriptor, 0o600)
    except OSError as error:
        if error.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise DatabasePermissionsError("SQLite database must not be a symlink") from None
        raise
    try:
        identity = _verify_descriptor(descriptor, 0o600, "database", directory=False)
        current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != identity:
            raise DatabasePermissionsError("SQLite database path changed while it was opened")
        return descriptor, identity
    except Exception:
        os.close(descriptor)
        raise


def prepare_sqlite_database_path(url: str) -> PreparedSQLitePath | None:
    """Create private SQLite paths and capture their stable identities."""
    database_path = _file_backed_sqlite_path(url)
    if database_path is None:
        return None
    # Resolve only the directory portion, once, up front. This accepts a
    # legitimately symlinked configured data directory (e.g. macOS's
    # /var -> /private/var, or a user symlinking data/ onto another
    # volume) while leaving the database filename itself untouched, so a
    # symlinked *file* is still caught below. The resolved parent is
    # walked component-by-component with O_NOFOLLOW exactly as before,
    # which still catches a component being swapped for a symlink between
    # this resolve() and the walk.
    database_path = database_path.parent.resolve() / database_path.name
    directory_fd = _open_data_directory(database_path.parent, create=True)
    try:
        directory_metadata = os.fstat(directory_fd)
        directory_identity = (directory_metadata.st_dev, directory_metadata.st_ino)
        descriptor, identity = _open_database_file(directory_fd, database_path.name)
        os.close(descriptor)
        return PreparedSQLitePath(database_path, directory_identity, identity)
    finally:
        os.close(directory_fd)


def _open_prepared_sqlite_path(prepared: PreparedSQLitePath) -> tuple[int, int]:
    directory_fd = _open_data_directory(prepared.database_path.parent, create=False)
    try:
        directory_metadata = os.fstat(directory_fd)
        if (directory_metadata.st_dev, directory_metadata.st_ino) != prepared.directory_identity:
            raise DatabasePermissionsError("SQLite data directory changed before connection")
        descriptor, actual = _open_database_file(directory_fd, prepared.database_path.name)
        if actual != prepared.database_identity:
            os.close(descriptor)
            raise DatabasePermissionsError("SQLite database path changed before connection")
        return directory_fd, descriptor
    except Exception:
        os.close(directory_fd)
        raise


def validate_prepared_sqlite_path(prepared: PreparedSQLitePath) -> None:
    """Fail closed when a prepared SQLite directory entry no longer matches."""
    directory_fd, descriptor = _open_prepared_sqlite_path(prepared)
    try:
        _verify_descriptor(descriptor, 0o600, "database", directory=False)
    finally:
        os.close(descriptor)
        os.close(directory_fd)


def create_sqlite_connection_creator(
    url: str, prepared: PreparedSQLitePath
) -> Callable[[], sqlite3.Connection]:
    """Build a DB-API opener that validates identity before every pool connection."""
    parsed = _parsed_url(url)
    dialect = parsed.get_dialect()()
    connect_args, connect_kwargs = dialect.create_connect_args(parsed)
    dbapi_connect = cast(Callable[..., sqlite3.Connection], sqlite3.connect)

    def connect() -> sqlite3.Connection:
        directory_fd, descriptor = _open_prepared_sqlite_path(prepared)
        connection: sqlite3.Connection | None = None
        try:
            connection = dbapi_connect(*connect_args, **connect_kwargs)
            validate_prepared_sqlite_path(prepared)
            return connection
        except Exception:
            if connection is not None:
                connection.close()
            raise
        finally:
            os.close(descriptor)
            os.close(directory_fd)

    return connect


def configure_sqlite_connection(connection: sqlite3.Connection, *, file_backed: bool) -> None:
    """Apply and verify the required SQLite settings on one DB-API connection."""
    cursor = connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        if file_backed:
            journal_mode = cursor.execute("PRAGMA journal_mode=WAL").fetchone()
            if journal_mode is None or str(journal_mode[0]).lower() != "wal":
                raise DatabasePragmaError("SQLite journal mode must be WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA synchronous=NORMAL")
        if cursor.execute("PRAGMA foreign_keys").fetchone() != (1,):
            raise DatabasePragmaError("SQLite foreign key enforcement could not be enabled")
        if file_backed:
            if cursor.execute("PRAGMA busy_timeout").fetchone() != (5000,):
                raise DatabasePragmaError("SQLite busy timeout could not be configured")
            if cursor.execute("PRAGMA synchronous").fetchone() != (1,):
                raise DatabasePragmaError("SQLite synchronous mode could not be configured")
    except DatabasePragmaError:
        raise
    except sqlite3.Error:
        raise DatabasePragmaError("SQLite safety PRAGMA configuration failed") from None
    finally:
        cursor.close()


def _alembic_config() -> Config:
    config = Config(str(REPO_ROOT / "alembic.ini"))
    # alembic.ini's own `script_location = app/tracker/alembic` is resolved by
    # Alembic against the process's current working directory, not against
    # the .ini file's location -- so invoking the CLI from anywhere other
    # than the repo root (a perfectly normal thing to do) makes Alembic look
    # for a nonexistent `<cwd>/app/tracker/alembic` and raise `CommandError`.
    # Setting it here, anchored to `REPO_ROOT`, makes it immune to both the
    # caller's cwd and any future drift between the .ini file and this
    # module's idea of where the repo root is.
    config.set_main_option("script_location", str(REPO_ROOT / "app" / "tracker" / "alembic"))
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


def _sqlite_schema_ddl(connection: Connection) -> list[dict[str, str | None]]:
    rows = connection.exec_driver_sql(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' AND name != 'alembic_version' "
        "ORDER BY type, name"
    ).mappings()
    return [
        {
            "type": str(row["type"]),
            "name": str(row["name"]),
            "table": str(row["tbl_name"]),
            "sql": " ".join(str(row["sql"]).split()) if row["sql"] is not None else None,
        }
        for row in rows
    ]


def _schema_fingerprint(
    connection: Connection, tables: frozenset[str]
) -> dict[str, JsonValue]:
    inspector = inspect(connection)
    raw: dict[str, Any] = {
        "tables": {
            table: {
                "columns": inspector.get_columns(table),
                "pk": inspector.get_pk_constraint(table),
                "indexes": inspector.get_indexes(table),
                "uniques": inspector.get_unique_constraints(table),
                "checks": inspector.get_check_constraints(table),
                "foreign_keys": inspector.get_foreign_keys(table),
            }
            for table in sorted(tables)
        },
        "sqlite_schema": _sqlite_schema_ddl(connection),
    }
    return cast(dict[str, JsonValue], _normalize_reflection(raw))


def _verify_legacy_schema_fingerprint(connection: Connection) -> None:
    baseline = create_engine("sqlite:///:memory:")
    try:
        with baseline.begin() as baseline_connection:
            _run_alembic(baseline_connection, LEGACY_BASELINE_REVISION)
        with baseline.connect() as baseline_connection:
            expected = _schema_fingerprint(baseline_connection, LEGACY_TABLES)
    finally:
        baseline.dispose()
    actual = _schema_fingerprint(connection, LEGACY_TABLES)
    if actual != expected:
        raise UnknownLegacySchema("unversioned database does not match the legacy baseline")


def _new_backup_name(source_path: Path) -> str:
    return (
        f"{source_path.name}.pre-alembic-"
        f"{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}-{uuid.uuid4().hex}.bak"
    )


def _reserve_backup(directory_fd: int, name: str) -> tuple[int, FileIdentity]:
    _raise_if_symlink(name, directory_fd=directory_fd, label="backup")
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(name, flags, 0o600, dir_fd=directory_fd)
    except FileExistsError:
        _raise_if_symlink(name, directory_fd=directory_fd, label="backup")
        raise
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise DatabasePermissionsError("SQLite backup must not be a symlink") from None
        raise
    try:
        os.fchmod(descriptor, 0o600)
        identity = _verify_descriptor(descriptor, 0o600, "backup", directory=False)
        return descriptor, identity
    except Exception:
        os.close(descriptor)
        raise


def _unlink_reserved_backup(directory_fd: int, name: str, identity: FileIdentity) -> None:
    try:
        current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    if stat.S_ISREG(current.st_mode) and (current.st_dev, current.st_ino) == identity:
        os.unlink(name, dir_fd=directory_fd)


def _backup_sqlite_database(
    connection: Connection, prepared: PreparedSQLitePath | None = None
) -> None:
    """Create a collision-safe private backup while the migration lock is held.

    `prepared` -- when the caller has one (see `upgrade_database`) -- is the
    already-validated `PreparedSQLitePath` captured by
    `prepare_sqlite_database_path` at engine-creation time, whose
    `database_path` has already had its parent resolved once
    (`.parent.resolve()`, the same normalization `prepare_sqlite_database_path`
    itself documents accepting: macOS's `/var -> /private/var`, or a data
    directory a user has deliberately symlinked onto another volume).

    Re-deriving the path from `connection.engine.url` instead (the previous
    behavior, still used as a fallback when no `prepared` is available) skips
    that resolution, so `_open_data_directory`'s O_NOFOLLOW component walk
    trips on the ancestor symlink itself -- a legacy database sitting under a
    symlinked data directory could never be adopted, even though
    `prepare_sqlite_database_path` explicitly supports that layout for every
    other code path.
    """
    source_path: Path | None
    if prepared is not None:
        source_path = prepared.database_path
    else:
        source_path = _sqlite_database_path(connection.engine)
        if source_path is None:
            return
    driver_connection = connection.connection.driver_connection
    if not isinstance(driver_connection, sqlite3.Connection):
        raise DatabaseConnectionError("SQLite connection is unavailable")
    directory_fd = _open_data_directory(source_path.parent, create=False)
    backup_name = _new_backup_name(source_path)
    descriptor: int | None = None
    destination: sqlite3.Connection | None = None
    identity: FileIdentity | None = None
    try:
        descriptor, identity = _reserve_backup(directory_fd, backup_name)
        destination = sqlite3.connect(":memory:")
        configure_sqlite_connection(driver_connection, file_backed=True)
        configure_sqlite_connection(destination, file_backed=False)
        driver_connection.backup(destination)
        serialized = destination.serialize()
        os.ftruncate(descriptor, 0)
        os.lseek(descriptor, 0, os.SEEK_SET)
        written = 0
        while written < len(serialized):
            written += os.write(descriptor, serialized[written:])
        os.fsync(descriptor)
        current = os.stat(backup_name, dir_fd=directory_fd, follow_symlinks=False)
        descriptor_metadata = os.fstat(descriptor)
        if (current.st_dev, current.st_ino) != identity or (
            descriptor_metadata.st_dev,
            descriptor_metadata.st_ino,
        ) != identity:
            raise DatabasePermissionsError("SQLite backup path changed while it was open")
        _verify_descriptor(descriptor, 0o600, "backup", directory=False)
    except Exception:
        if identity is not None:
            _unlink_reserved_backup(directory_fd, backup_name, identity)
        raise
    finally:
        try:
            if destination is not None:
                destination.close()
        finally:
            try:
                if descriptor is not None:
                    os.close(descriptor)
            finally:
                os.close(directory_fd)


def _set_exclusive_locking(connection: Connection) -> None:
    mode = connection.exec_driver_sql("PRAGMA locking_mode=EXCLUSIVE").scalar_one()
    if str(mode).lower() != "exclusive":
        raise DatabasePragmaError("SQLite exclusive migration locking is unavailable")
    connection.exec_driver_sql("BEGIN EXCLUSIVE")


def _release_exclusive_locking(connection: Connection) -> None:
    if connection.in_transaction():
        connection.rollback()
    connection.exec_driver_sql("PRAGMA locking_mode=NORMAL")
    connection.commit()


def upgrade_database(
    engine: Engine, revision: str = "head", prepared_path: PreparedSQLitePath | None = None
) -> None:
    """Upgrade SQLite, adopting only the locked and exact historical schema.

    `prepared_path` lets a caller thread through the `PreparedSQLitePath`
    `create_engine_for` already computed and validated for this engine, so
    `_backup_sqlite_database` can reuse its correctly-resolved
    `database_path` during legacy adoption instead of re-deriving one from
    the raw engine URL (see that function's docstring). When omitted, this
    falls back to whatever `create_engine_for` stashed on the engine itself
    (`engine._prepared_sqlite_path`) -- set for every engine it builds -- so
    existing callers that only ever pass `engine` still get the fix for
    free. Only an engine built by hand (e.g. `sqlalchemy.create_engine`
    directly, bypassing `create_engine_for`) falls all the way back to the
    legacy re-derivation.
    """
    # Phase 1 supports SQLite only. Reject another real dialect before reflection so
    # backend-specific inspection and all schema mutation remain unreachable.
    if engine.dialect.name != "sqlite":
        raise LegacyAdoptionUnsupported("database migrations are supported only for SQLite")

    if prepared_path is None:
        prepared_path = cast(
            "PreparedSQLitePath | None", getattr(engine, "_prepared_sqlite_path", None)
        )

    config = _alembic_config()
    with engine.connect() as connection:
        tables = set(inspect(connection).get_table_names())
        has_alembic_version = "alembic_version" in tables
        unversioned = tables - {"alembic_version"}
        needs_adoption = not has_alembic_version and unversioned == LEGACY_TABLES
        if not has_alembic_version and unversioned and not needs_adoption:
            raise UnknownLegacySchema("unversioned database contains unknown tables")

        if not needs_adoption:
            config.attributes["connection"] = connection
            command.upgrade(config, revision)
            connection.commit()
            return

        # The preliminary reflection only selects the adoption path. Re-check everything
        # after the exclusive lock is acquired so no pre-lock observation is trusted.
        connection.commit()
        _set_exclusive_locking(connection)
        try:
            locked_tables = set(inspect(connection).get_table_names())
            if locked_tables != LEGACY_TABLES:
                raise UnknownLegacySchema("unversioned database changed before adoption lock")
            _verify_legacy_schema_fingerprint(connection)
            result = connection.exec_driver_sql("PRAGMA integrity_check").scalar_one()
            if result != "ok":
                raise DatabaseIntegrityError("SQLite integrity check failed")
            # End the read transaction while retaining SQLite's EXCLUSIVE locking mode.
            # No other connection can enter before the backup and migration transaction.
            connection.commit()
            _backup_sqlite_database(connection, prepared_path)
            connection.exec_driver_sql("BEGIN EXCLUSIVE")
            config.attributes["connection"] = connection
            command.stamp(config, LEGACY_BASELINE_REVISION)
            command.upgrade(config, revision)
            connection.commit()
        except Exception:
            if connection.in_transaction():
                connection.rollback()
            raise
        finally:
            _release_exclusive_locking(connection)
            # SQLite retains an EXCLUSIVE-mode file lock until the DB-API connection
            # itself closes, even after switching back to NORMAL. Do not return that
            # handle to SQLAlchemy's pool with the migration lock still attached.
            if _sqlite_database_path(engine) is not None:
                connection.invalidate()
