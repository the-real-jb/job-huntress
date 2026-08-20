import json
import os
import sqlite3
import stat
from pathlib import Path
from typing import cast

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_mock_engine, inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, select

from app.config.settings import Settings
from app.tracker import migrations
from app.tracker.db import create_engine_for, init_db
from app.tracker.migrations import (
    DatabaseConnectionError,
    DatabasePermissionsError,
    LegacyAdoptionUnsupported,
    UnknownLegacySchema,
    upgrade_database,
)
from app.tracker.models import ApplicationPacketRow, AuditEvent, JobLead, SchemaVersion

LEGACY_MODELS = (JobLead, ApplicationPacketRow, AuditEvent, SchemaVersion)


def test_deliberate_database_setup_failures_share_one_safe_base() -> None:
    base = getattr(migrations, "DatabaseSetupError", None)
    migration_error = getattr(migrations, "DatabaseMigrationError", None)

    assert base is not None
    assert migration_error is not None
    assert all(
        issubclass(error_type, base)
        for error_type in (
            migrations.UnknownLegacySchema,
            migrations.LegacyAdoptionUnsupported,
            migrations.DatabasePermissionsError,
            migrations.DatabaseIntegrityError,
            migrations.DatabasePragmaError,
            migrations.DatabaseConnectionError,
            migration_error,
        )
    )


def create_exact_legacy_schema(engine: object) -> None:
    """Build exactly the four tables written by the pre-Alembic application."""
    tables = [model.__table__ for model in LEGACY_MODELS]
    SQLModel.metadata.create_all(engine, tables=tables)  # type: ignore[arg-type]
    with Session(engine) as session:  # type: ignore[arg-type]
        session.add(SchemaVersion(id=1, version=1))
        session.commit()


def test_upgrade_database_builds_fresh_schema_and_seeds_schema_version(settings: Settings) -> None:
    engine = create_engine_for(settings)

    upgrade_database(engine)

    assert set(inspect(engine).get_table_names()) >= {
        "alembic_version",
        "joblead",
        "applicationpacketrow",
        "auditevent",
        "schemaversion",
    }
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    with Session(engine) as session:
        schema_version = session.get(SchemaVersion, 1)
        assert schema_version is not None
        assert schema_version.version == 1


def test_upgrade_database_adopts_and_backs_up_legacy_schema(settings: Settings) -> None:
    engine = create_engine_for(settings)
    create_exact_legacy_schema(engine)
    with Session(engine) as session:
        lead = JobLead(
            source="manual",
            description_raw="raw",
            description_clean="clean",
            red_flags=["legacy-json"],
        )
        session.add(lead)
        session.flush()
        lead_id = lead.id
        session.add(
            ApplicationPacketRow(
                job_lead_id=lead.id,
                resume_variant="qa",
                tailored_summary="summary",
                recruiter_message="draft",
            )
        )
        session.add(
            AuditEvent(
                event_type="legacy",
                job_lead_id=lead.id,
                payload={"nested": {"retained": True}},
            )
        )
        session.commit()

    upgrade_database(engine)

    backups = list(settings.data_dir.glob("test.db.pre-alembic-*.bak"))
    assert len(backups) == 1
    assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600
    with sqlite3.connect(backups[0]) as backup:
        backup.execute("PRAGMA foreign_keys=ON")
        assert backup.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        clean, red_flags = backup.execute(
            "SELECT description_clean, red_flags FROM joblead"
        ).fetchone()
        assert clean == "clean"
        assert json.loads(red_flags) == ["legacy-json"]
        assert backup.execute(
            "SELECT packet.job_lead_id FROM applicationpacketrow AS packet "
            "JOIN joblead AS lead ON lead.id = packet.job_lead_id"
        ).fetchone() == (lead_id,)
        payload = backup.execute("SELECT payload FROM auditevent").fetchone()[0]
        assert json.loads(payload) == {"nested": {"retained": True}}
    with Session(engine) as session:
        assert session.exec(select(JobLead)).one().description_clean == "clean"


def test_upgrade_rejects_unknown_unversioned_schema(settings: Settings) -> None:
    engine = create_engine_for(settings)
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE mystery (id INTEGER PRIMARY KEY)")

    with pytest.raises(UnknownLegacySchema):
        upgrade_database(engine)


def test_upgrade_rejects_legacy_table_with_missing_column(settings: Settings) -> None:
    engine = create_engine_for(settings)
    create_exact_legacy_schema(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE joblead DROP COLUMN description_clean")

    with pytest.raises(UnknownLegacySchema):
        upgrade_database(engine)


def test_backup_failure_aborts_before_stamp(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_engine_for(settings)
    create_exact_legacy_schema(engine)
    monkeypatch.setattr(
        "app.tracker.migrations._backup_sqlite_database",
        lambda _connection, _prepared=None: (_ for _ in ()).throw(OSError("disk full")),
    )

    with pytest.raises(OSError, match="disk full"):
        upgrade_database(engine)

    assert "alembic_version" not in inspect(engine).get_table_names()


def test_legacy_adoption_rejects_non_sqlite_dialect_before_inspection() -> None:
    """A SQLAlchemy mock engine supplies a real PostgreSQL dialect without a live server."""
    emitted_sql: list[object] = []
    mock_engine = create_mock_engine(
        "postgresql://user:password@localhost/database",
        lambda statement, *multiparams, **params: emitted_sql.append(statement),
    )
    engine = cast(Engine, mock_engine)

    with pytest.raises(LegacyAdoptionUnsupported):
        upgrade_database(engine)

    assert emitted_sql == []


def test_file_backed_sqlite_enables_safety_pragmas_and_foreign_keys(settings: Settings) -> None:
    engine = create_engine_for(settings)
    init_db(engine)

    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert connection.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
        assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 5000
        assert connection.exec_driver_sql("PRAGMA synchronous").scalar_one() == 1
        with pytest.raises(IntegrityError):
            connection.exec_driver_sql(
                "INSERT INTO applicationpacketrow "
                "(id, job_lead_id, resume_variant, tailored_summary, recruiter_message, "
                "application_notes, created_at) "
                "VALUES ('orphan', 'missing', 'qa', 'summary', 'message', '', CURRENT_TIMESTAMP)"
            )


def test_file_backed_sqlite_self_heals_broad_permissions_on_preexisting_paths(
    tmp_path: Path,
) -> None:
    """A pre-existing data directory or database file left at a broader mode
    than 0700/0600 -- e.g. the 0755 that plain `mkdir` (and the repo's
    committed `data/`) produce -- must be corrected in place, not refused.
    Refusing here is the out-of-box regression: a fresh clone's `data/` is
    0755 and the tool must still run against it.
    """
    data_dir = tmp_path / "data"
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{data_dir}/private.db",
        data_dir=data_dir,
    )
    engine = create_engine_for(settings)
    init_db(engine)
    database = data_dir / "private.db"
    assert stat.S_IMODE(data_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(database.stat().st_mode) == 0o600

    os.chmod(data_dir, 0o755)
    create_engine_for(settings)
    assert stat.S_IMODE(data_dir.stat().st_mode) == 0o700

    os.chmod(database, 0o644)
    create_engine_for(settings)
    assert stat.S_IMODE(database.stat().st_mode) == 0o600


def test_alembic_config_script_location_is_independent_of_cwd(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`alembic.ini`'s own `script_location = app/tracker/alembic` is a path
    relative to the process's *current working directory*, not to the .ini
    file itself -- Alembic resolves it that way regardless of what directory
    `Config(str(REPO_ROOT / "alembic.ini"))` was constructed with. Running
    the CLI from anywhere other than the repo root (a normal thing to do)
    used to make Alembic look for a nonexistent `<cwd>/app/tracker/alembic`
    and raise `CommandError`. `_alembic_config` must set the option
    programmatically, anchored to `REPO_ROOT`, so it no longer depends on
    the caller's cwd at all.
    """
    monkeypatch.chdir(tmp_path)

    config = migrations._alembic_config()

    assert config.get_main_option("script_location") == str(
        migrations.REPO_ROOT / "app" / "tracker" / "alembic"
    )


def test_upgrade_database_succeeds_when_invoked_outside_the_repo_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """End-to-end reproduction of the CLI regression verified from `/tmp`:
    `python -m app ingest ...` died with `alembic.util.exc.CommandError:
    Path doesn't exist: app/tracker/alembic` whenever the CLI was invoked
    from outside the repo root, because Alembic resolved the .ini file's
    relative `script_location` against the process cwd. This test changes
    the cwd the same way and drives the same `create_engine_for` +
    `init_db`/`upgrade_database` path the CLI uses, entirely outside
    `tmp_path`'s own directory tree assumptions about cwd.
    """
    outside_root = tmp_path / "outside-repo-root"
    outside_root.mkdir()
    monkeypatch.chdir(outside_root)
    data_dir = outside_root / "data"
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{data_dir}/cwd-independent.db",
        data_dir=data_dir,
    )

    engine = create_engine_for(settings)
    upgrade_database(engine)

    assert "joblead" in inspect(engine).get_table_names()


def test_running_a_migration_does_not_disable_preexisting_application_loggers(
    settings: Settings,
) -> None:
    """`app/tracker/alembic/env.py` calls `logging.config.fileConfig` on
    every `upgrade_database` invocation (i.e. essentially every CLI run).
    `fileConfig`'s default `disable_existing_loggers=True` sets
    `.disabled = True` on every logger that already exists at that moment
    and is not itself named in `alembic.ini`'s `[loggers]` section (only
    `root`, `sqlalchemy`, `alembic` are) -- permanently, since nothing ever
    resets `Logger.disabled` back. Every `logging.getLogger(__name__)` in
    `app.documents` (jd_parser, company_recon, cover_letter_generator) is
    created at import time, long before a migration ever runs, so without
    `disable_existing_loggers=False` this silently defeats this project's
    LLM-failure WARNING logging the moment the first migration runs in a
    process -- which happens before enrichment ever gets a chance to log
    anything.
    """
    import logging

    victim_logger = logging.getLogger("app.documents.jd_parser")
    victim_logger.disabled = False

    engine = create_engine_for(settings)
    upgrade_database(engine)

    assert victim_logger.disabled is False


def test_alembic_env_never_stores_or_exposes_percent_encoded_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "percent%25encoded-password"
    database_url = f"postgresql://user:{secret}@localhost/database"
    config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    monkeypatch.setenv("ALEMBIC_DATABASE_URL", database_url)

    with pytest.raises(DatabaseConnectionError) as caught:
        command.current(config)

    assert config.get_main_option("sqlalchemy.url") == "sqlite://"
    assert secret not in str(caught.value)
    assert database_url not in str(caught.value)


def test_sqlite_pysqlite_file_url_gets_private_paths_and_safety_pragmas(tmp_path: Path) -> None:
    data_dir = tmp_path / "driver-qualified"
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{data_dir}/qualified.db",
        data_dir=data_dir,
    )

    engine = create_engine_for(settings)
    init_db(engine)

    assert stat.S_IMODE(data_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE((data_dir / "qualified.db").stat().st_mode) == 0o600
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert connection.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
        assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 5000
        assert connection.exec_driver_sql("PRAGMA synchronous").scalar_one() == 1


def test_backup_connections_use_the_shared_verified_pragma_configurator(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_engine_for(settings)
    create_exact_legacy_schema(engine)
    observed: list[tuple[bool, int, str]] = []
    configure = migrations.configure_sqlite_connection

    def recording_configurator(connection: sqlite3.Connection, *, file_backed: bool) -> None:
        configure(connection, file_backed=file_backed)
        observed.append(
            (
                file_backed,
                connection.execute("PRAGMA foreign_keys").fetchone()[0],
                connection.execute("PRAGMA journal_mode").fetchone()[0],
            )
        )

    monkeypatch.setattr(migrations, "configure_sqlite_connection", recording_configurator)

    upgrade_database(engine)

    assert observed == [(True, 1, "wal"), (False, 1, "memory")]


@pytest.mark.parametrize(
    "drift_sql",
    [
        "CREATE TRIGGER unexpected_trigger AFTER INSERT ON joblead BEGIN SELECT 1; END",
        "CREATE VIEW unexpected_view AS SELECT id FROM joblead",
    ],
)
def test_upgrade_rejects_extra_legacy_trigger_or_view(
    settings: Settings, drift_sql: str
) -> None:
    engine = create_engine_for(settings)
    create_exact_legacy_schema(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(drift_sql)

    with pytest.raises(UnknownLegacySchema):
        upgrade_database(engine)

    assert "alembic_version" not in inspect(engine).get_table_names()


def test_upgrade_rejects_legacy_check_constraint_ddl_drift(settings: Settings) -> None:
    engine = create_engine_for(settings)
    create_exact_legacy_schema(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE schemaversion RENAME TO old_schemaversion")
        connection.exec_driver_sql(
            "CREATE TABLE schemaversion ("
            "id INTEGER NOT NULL, version INTEGER NOT NULL CHECK (version > 0), PRIMARY KEY (id))"
        )
        connection.exec_driver_sql(
            "INSERT INTO schemaversion (id, version) SELECT id, version FROM old_schemaversion"
        )
        connection.exec_driver_sql("DROP TABLE old_schemaversion")

    with pytest.raises(UnknownLegacySchema):
        upgrade_database(engine)

    assert "alembic_version" not in inspect(engine).get_table_names()


def test_legacy_adoption_holds_exclusive_lock_through_backup_and_stamp(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_engine_for(settings)
    create_exact_legacy_schema(engine)
    database_path = settings.data_dir / "test.db"
    original_backup = migrations._backup_sqlite_database
    original_stamp = migrations.command.stamp

    def assert_competing_schema_write_is_blocked(table_name: str) -> None:
        with sqlite3.connect(database_path, timeout=0) as competitor:
            competitor.execute("PRAGMA busy_timeout=0")
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                competitor.execute(f"CREATE TABLE {table_name} (id INTEGER PRIMARY KEY)")

    def guarded_backup(
        connection: Connection, prepared: migrations.PreparedSQLitePath | None = None
    ) -> None:
        assert_competing_schema_write_is_blocked("race_during_backup")
        original_backup(connection, prepared)

    def guarded_stamp(config: Config, revision: str) -> None:
        assert_competing_schema_write_is_blocked("race_during_stamp")
        original_stamp(config, revision)

    monkeypatch.setattr(migrations, "_backup_sqlite_database", guarded_backup)
    monkeypatch.setattr(migrations.command, "stamp", guarded_stamp)

    upgrade_database(engine)

    with sqlite3.connect(database_path, timeout=0) as competitor:
        competitor.execute("CREATE TABLE write_after_migration (id INTEGER PRIMARY KEY)")
    assert "write_after_migration" in inspect(engine).get_table_names()
    assert "race_during_backup" not in inspect(engine).get_table_names()
    assert "race_during_stamp" not in inspect(engine).get_table_names()


def test_file_backed_sqlite_accepts_legitimately_symlinked_data_directory(
    tmp_path: Path,
) -> None:
    """A symlinked *configured* data directory (macOS's /var -> /private/var,
    or a user symlinking data/ onto another volume) is a legitimate setup
    and must work -- the guard exists to stop a path component being swapped
    mid-walk, not to forbid symlinks outright. The configured directory path
    is resolved once, up front, then walked with the same O_NOFOLLOW
    component-by-component logic as before.
    """
    real_directory = tmp_path / "real-data"
    real_directory.mkdir(mode=0o700)
    symlink_directory = tmp_path / "linked-data"
    symlink_directory.symlink_to(real_directory, target_is_directory=True)
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{symlink_directory}/database.db",
        data_dir=symlink_directory,
    )

    engine = create_engine_for(settings)
    init_db(engine)

    database = real_directory / "database.db"
    assert database.exists()
    assert stat.S_IMODE(real_directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(database.stat().st_mode) == 0o600


def test_legacy_adoption_backs_up_a_database_under_a_symlinked_data_directory(
    tmp_path: Path,
) -> None:
    """The intersection `test_file_backed_sqlite_accepts_legitimately_symlinked_data_directory`
    and `test_upgrade_database_adopts_and_backs_up_legacy_schema` each cover
    half of: a *legacy* (pre-Alembic) database living under a *symlinked*
    configured data directory (macOS's `/var -> /private/var`, or a user
    symlinking `data/` onto another volume). `prepare_sqlite_database_path`
    resolves the configured directory once up front specifically to support
    this layout, but `_backup_sqlite_database` used to re-derive its own
    unresolved path from the raw engine URL and trip its own O_NOFOLLOW
    guard on the ancestor symlink -- the adoption backup (and therefore the
    whole legacy adoption) failed with `DatabasePermissionsError: SQLite
    data directory must not be a symlink`, even though this exact layout is
    the one `prepare_sqlite_database_path`'s own comment names as supported.
    """
    real_directory = tmp_path / "real-data"
    real_directory.mkdir(mode=0o700)
    symlink_directory = tmp_path / "linked-data"
    symlink_directory.symlink_to(real_directory, target_is_directory=True)
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{symlink_directory}/legacy.db",
        data_dir=symlink_directory,
    )
    engine = create_engine_for(settings)
    create_exact_legacy_schema(engine)

    upgrade_database(engine)

    assert "alembic_version" in inspect(engine).get_table_names()
    backups = list(real_directory.glob("legacy.db.pre-alembic-*.bak"))
    assert len(backups) == 1
    assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600


def test_file_backed_sqlite_rejects_symlink_database(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(mode=0o700)
    target = tmp_path / "target.db"
    target.touch(mode=0o600)
    database = data_dir / "database.db"
    database.symlink_to(target)
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{database}",
        data_dir=data_dir,
    )

    with pytest.raises(DatabasePermissionsError):
        create_engine_for(settings)


def test_legacy_backup_rejects_symlink_destination_before_stamp(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_engine_for(settings)
    create_exact_legacy_schema(engine)
    target = tmp_path / "backup-target"
    target.write_text("unchanged")
    backup_name = "test.db.pre-alembic-fixed.bak"
    (settings.data_dir / backup_name).symlink_to(target)
    monkeypatch.setattr(migrations, "_new_backup_name", lambda _: backup_name)

    with pytest.raises(DatabasePermissionsError):
        upgrade_database(engine)

    assert target.read_text() == "unchanged"
    assert "alembic_version" not in inspect(engine).get_table_names()


def test_legacy_backup_target_swap_never_writes_substituted_file(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_engine_for(settings)
    create_exact_legacy_schema(engine)
    target = tmp_path / "substituted-backup-target.db"
    with sqlite3.connect(target) as target_connection:
        target_connection.execute("CREATE TABLE sentinel (value TEXT NOT NULL)")
        target_connection.execute("INSERT INTO sentinel VALUES ('unchanged')")
    os.chmod(target, 0o600)
    target_before = target.read_bytes()
    original_reserve = migrations._reserve_backup

    def swap_after_reserve(directory_fd: int, name: str) -> tuple[int, tuple[int, int]]:
        descriptor, identity = original_reserve(directory_fd, name)
        os.unlink(name, dir_fd=directory_fd)
        os.symlink(target, name, dir_fd=directory_fd)
        return descriptor, identity

    monkeypatch.setattr(migrations, "_reserve_backup", swap_after_reserve)

    with pytest.raises(DatabasePermissionsError):
        upgrade_database(engine)

    assert target.read_bytes() == target_before
    with sqlite3.connect(target) as target_connection:
        assert target_connection.execute("SELECT value FROM sentinel").fetchone() == (
            "unchanged",
        )
    assert "alembic_version" not in inspect(engine).get_table_names()


def test_primary_database_target_swap_before_first_open_never_writes_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "primary-swap"
    database = data_dir / "primary.db"
    target = tmp_path / "substituted-primary-target.db"
    with sqlite3.connect(target) as target_connection:
        target_connection.execute("CREATE TABLE sentinel (value TEXT NOT NULL)")
        target_connection.execute("INSERT INTO sentinel VALUES ('unchanged')")
    os.chmod(target, 0o600)
    target_before = target.read_bytes()
    real_connect = sqlite3.connect
    swapped = False

    def connect_after_swap(
        database_argument: str | Path, *args: object, **kwargs: object
    ) -> sqlite3.Connection:
        nonlocal swapped
        if Path(database_argument) == database and not swapped:
            database.unlink()
            database.symlink_to(target)
            swapped = True
        return real_connect(database_argument, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(sqlite3, "connect", connect_after_swap)
    monkeypatch.setattr(sqlite3.dbapi2, "connect", connect_after_swap)
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{database}",
        data_dir=data_dir,
    )

    with pytest.raises(DatabasePermissionsError):
        create_engine_for(settings)

    assert target.read_bytes() == target_before
    with sqlite3.connect(target) as target_connection:
        assert target_connection.execute("SELECT value FROM sentinel").fetchone() == (
            "unchanged",
        )


def test_every_primary_connection_revalidates_identity_before_pragmas_and_writes(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "connection-swap"
    database = data_dir / "primary.db"
    detached_database = data_dir / "detached-primary.db"
    target = tmp_path / "later-substituted-target.db"
    with sqlite3.connect(target) as target_connection:
        target_connection.execute("CREATE TABLE sentinel (value TEXT NOT NULL)")
        target_connection.execute("INSERT INTO sentinel VALUES ('unchanged')")
    os.chmod(target, 0o600)
    target_before = target.read_bytes()
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{database}",
        data_dir=data_dir,
    )
    engine = create_engine_for(settings)

    with engine.connect() as original_connection:
        database.rename(detached_database)
        database.symlink_to(target)

        with pytest.raises(DatabasePermissionsError):
            engine.connect()

        original_connection.exec_driver_sql(
            "CREATE TABLE remains_on_original (id INTEGER PRIMARY KEY)"
        )
        original_connection.commit()
        assert "remains_on_original" in inspect(original_connection).get_table_names()

    assert target.read_bytes() == target_before
    with sqlite3.connect(target) as target_connection:
        assert target_connection.execute("SELECT value FROM sentinel").fetchone() == (
            "unchanged",
        )


def test_idle_pooled_connection_revalidates_identity_before_checkout_write(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "idle-pool-swap"
    database = data_dir / "primary.db"
    detached_database = data_dir / "detached-primary.db"
    target = tmp_path / "idle-pool-substituted-target.db"
    with sqlite3.connect(target) as target_connection:
        target_connection.execute("CREATE TABLE sentinel (value TEXT NOT NULL)")
        target_connection.execute("INSERT INTO sentinel VALUES ('unchanged')")
    os.chmod(target, 0o600)
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{database}",
        data_dir=data_dir,
    )
    engine = create_engine_for(settings)
    init_db(engine)
    with engine.begin() as connection:
        pooled_dbapi_connection = connection.connection.driver_connection
        assert isinstance(pooled_dbapi_connection, sqlite3.Connection)
        connection.exec_driver_sql("CREATE TABLE original_marker (id INTEGER PRIMARY KEY)")

    database.rename(detached_database)
    database.symlink_to(target)
    detached_before = detached_database.read_bytes()
    target_before = target.read_bytes()
    entered_write_body = False
    checkout_error: DatabasePermissionsError | None = None

    try:
        with engine.begin() as connection:
            entered_write_body = True
            connection.exec_driver_sql("CREATE TABLE must_not_be_written (id INTEGER PRIMARY KEY)")
    except DatabasePermissionsError as error:
        checkout_error = error

    assert not entered_write_body
    assert checkout_error is not None
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        pooled_dbapi_connection.execute("SELECT 1")
    assert detached_database.read_bytes() == detached_before
    assert target.read_bytes() == target_before


def test_verified_sqlite_configurator_fails_closed_when_wal_is_unavailable() -> None:
    with (
        sqlite3.connect(":memory:") as connection,
        pytest.raises(migrations.DatabasePragmaError, match="journal mode"),
    ):
        migrations.configure_sqlite_connection(connection, file_backed=True)


def test_verify_descriptor_checks_ownership_before_ever_chmoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A directory not owned by the current user must be refused outright,
    never self-healed. Constructing a real not-my-uid directory requires
    root, which this suite cannot assume, so this exercises the guard
    directly: `os.getuid` is patched to simulate a mismatch, `os.fchmod` is
    patched to blow up if called at all, and the directory is *also* left
    at the wrong mode (0755) to prove the ownership check runs -- and
    rejects -- before any chmod is attempted, not merely that the two
    checks individually work.
    """
    directory = tmp_path / "not-mine"
    directory.mkdir(mode=0o755)
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    real_uid = os.getuid()
    try:
        # `migrations.os` is the same module object as `os` -- patching one
        # patches both -- so the replacement must not call the live
        # `os.getuid()` itself (that would recurse into its own patch).
        monkeypatch.setattr(migrations.os, "getuid", lambda: real_uid + 1)
        monkeypatch.setattr(
            migrations.os,
            "fchmod",
            lambda *_args: (_ for _ in ()).throw(AssertionError("must not chmod unowned path")),
        )

        with pytest.raises(DatabasePermissionsError, match="owned by the current user"):
            migrations._verify_descriptor(descriptor, 0o700, "data directory", directory=True)
    finally:
        os.close(descriptor)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o755


def test_ingest_succeeds_against_a_plain_mkdir_data_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The regression this whole fix targets: `pytest`'s `tmp_path` is
    created at 0700, so every other test in this module that hands
    `tmp_path` straight to `data_dir` passes by accident and would not have
    caught the real-world bug. The repo's committed `data/` -- and any
    directory a plain `mkdir()` produces -- is 0755. This test builds a
    scratch directory the same way (nested under `tmp_path`, via a bare
    `.mkdir()` rather than as `tmp_path` itself) to reproduce that exact
    starting mode, then runs a real ingest through `create_engine_for` +
    `init_db` end to end against it. Nothing is written under the repo's
    own `data/`.
    """
    scratch_root = tmp_path / "scratch-home"
    scratch_root.mkdir()
    data_dir = scratch_root / "data"
    data_dir.mkdir()
    assert stat.S_IMODE(data_dir.stat().st_mode) == 0o755, (
        "precondition: this must reproduce the repo's real data/ mode, not tmp_path's 0700"
    )
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{data_dir}/job_huntress.db",
        data_dir=data_dir,
    )

    engine = create_engine_for(settings)
    init_db(engine)

    assert stat.S_IMODE(data_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE((data_dir / "job_huntress.db").stat().st_mode) == 0o600
