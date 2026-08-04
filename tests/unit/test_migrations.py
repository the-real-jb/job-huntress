import json
import os
import sqlite3
import stat
from pathlib import Path

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, create_engine, select

from app.config.settings import Settings
from app.tracker.db import create_engine_for, init_db
from app.tracker.migrations import (
    DatabasePermissionsError,
    LegacyAdoptionUnsupported,
    UnknownLegacySchema,
    upgrade_database,
)
from app.tracker.models import ApplicationPacketRow, AuditEvent, JobLead, SchemaVersion

LEGACY_MODELS = (JobLead, ApplicationPacketRow, AuditEvent, SchemaVersion)


def create_exact_legacy_schema(engine: object) -> None:
    """Build exactly the four tables written by the pre-Alembic application."""
    tables = [model.__table__ for model in LEGACY_MODELS]
    SQLModel.metadata.create_all(engine, tables=tables)  # type: ignore[arg-type]
    with Session(engine) as session:  # type: ignore[arg-type]
        session.add(SchemaVersion(id=1, version=1))
        session.commit()


def reflect_legacy_schema_and_rows(engine: object) -> tuple[object, ...]:
    inspector = inspect(engine)  # type: ignore[arg-type]
    schema = tuple(
        (
            table,
            tuple(
                (column["name"], str(column["type"]), column["nullable"])
                for column in inspector.get_columns(table)
            ),
            tuple(sorted(index["name"] for index in inspector.get_indexes(table))),
            tuple(
                sorted(
                    foreign_key["name"] or "" for foreign_key in inspector.get_foreign_keys(table)
                )
            ),
        )
        for table in sorted(model.__tablename__ for model in LEGACY_MODELS)
    )
    with engine.connect() as connection:  # type: ignore[union-attr]
        rows = tuple(
            tuple(connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).all())
            for table in sorted(model.__tablename__ for model in LEGACY_MODELS)
        )
    return schema, rows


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
        lambda _: (_ for _ in ()).throw(OSError("disk full")),
    )

    with pytest.raises(OSError, match="disk full"):
        upgrade_database(engine)

    assert "alembic_version" not in inspect(engine).get_table_names()


def test_legacy_adoption_rejects_non_sqlite_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = create_engine("sqlite:///:memory:")
    create_exact_legacy_schema(engine)
    before = reflect_legacy_schema_and_rows(engine)
    monkeypatch.setattr(engine.dialect, "name", "postgresql")

    with pytest.raises(LegacyAdoptionUnsupported):
        upgrade_database(engine)

    assert "alembic_version" not in inspect(engine).get_table_names()
    assert reflect_legacy_schema_and_rows(engine) == before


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


def test_file_backed_sqlite_rejects_broad_permissions_and_creates_private_paths(
    tmp_path: Path,
) -> None:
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
    with pytest.raises(DatabasePermissionsError):
        create_engine_for(settings)

    os.chmod(data_dir, 0o700)
    os.chmod(database, 0o644)
    with pytest.raises(DatabasePermissionsError):
        create_engine_for(settings)
