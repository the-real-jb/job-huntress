# Recruiter Console Vertical Slice Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver an offline Typer/Rich recruiter workflow that scans a deterministic demo source,
persists immutable evidence and deterministic findings, and lets a user review and update ranked
jobs from the terminal.

**Architecture:** Add Alembic-managed recruiter tables beside the current tracker, a typed connector
registry, and a `ScanService` that owns durable run boundaries and per-posting units of work. Keep
the existing parser and scorer pure. A modular Typer application renders either Rich human output or
stable JSON while routing the seven existing flat commands through their current implementation.

**Tech Stack:** Python 3.11+, Pydantic 2, SQLModel/SQLAlchemy, Alembic, Typer, Rich, SQLite, PyYAML,
pytest, Ruff, and strict mypy.

## Global Constraints

- Python remains `>=3.11`; Ruff's line length remains 100 and mypy remains strict.
- SQLite is the local source of truth; new schema changes go through Alembic, not `create_all`.
- Parsing and scoring remain deterministic pure functions with no CLI, database, network, or LLM imports.
- The complete demo path requires no network access, API key, browser, or external scheduler.
- The numeric fit score is produced only by the existing deterministic scoring rules.
- New evidence is append-only; rescans never overwrite posting snapshots or findings.
- No command submits an application, sends a recruiter message, bypasses CAPTCHA, or scrapes a login.
- The demo connector has immutable `source_id`, `version`, and `config_schema_version` values.
- Human output uses Rich; `--format json` uses stable keys and writes diagnostics only to stderr.
- `python -m app` keeps all seven existing flat commands working for one compatibility release.
- The first demo scan creates three leads graded A, B, and D; the second adds no leads or snapshots.

---

## File Structure

### Migration and persistence

- Modify `pyproject.toml` — runtime dependencies and `huntress` console entry point.
- Modify `app/tracker/db.py` — run migrations and retain session management.
- Create `alembic.ini` — repository-local migration configuration.
- Create `app/tracker/alembic/env.py` and `script.py.mako` — Alembic runtime.
- Create `app/tracker/alembic/versions/0001_legacy_baseline.py` — current tracker schema.
- Create `app/tracker/alembic/versions/0002_recruiter_slice.py` — minimal recruiter schema.
- Create `app/tracker/migrations.py` — integrity check, legacy adoption, backup, and upgrade.
- Create `app/tracker/recruiter_models.py` — source, run, snapshot, finding, and outbox rows.
- Create `app/tracker/recruiter_repository.py` — flush-only recruiter persistence methods.
- Create `app/tracker/uow.py` — posting transaction boundary.

### Sources and services

- Create `app/sources/contracts.py` — connector protocol and immutable scan DTOs.
- Create `app/sources/demo_data.py` — packaged A/B/D demo postings.
- Create `app/sources/demo.py` — deterministic, paginated demo connector.
- Create `app/sources/registry.py` — explicit connector registry.
- Create `app/services/analyze_posting.py` — reusable deterministic parse/score result.
- Modify `app/services/import_job.py` — call the shared deterministic analyzer.
- Create `app/services/scan_sources.py` — invocation/run orchestration and idempotent persistence.
- Create `app/services/review_queue.py` — queue ordering, detail retrieval, and reviewed transition.
- Create `app/services/demo_reset.py` — narrowly scoped demo cleanup and reseed.

### Terminal and tests

- Create `app/legacy_cli.py` — unchanged argparse compatibility implementation moved from `app/cli.py`.
- Replace `app/cli.py` — Typer application, legacy dispatch, and console entry point.
- Create `app/console/context.py`, `output.py`, `scan_commands.py`, `job_commands.py`, and
  `demo_commands.py` — focused terminal modules.
- Modify `README.md` — installation and exact offline walkthrough.
- Create migration, connector, repository, scan, and console tests named in the tasks below.

---

### Task 1: Bootstrap Alembic Without Breaking Existing Databases

**Files:**
- Modify: `pyproject.toml`
- Modify: `app/tracker/db.py`
- Create: `alembic.ini`
- Create: `app/tracker/alembic/env.py`
- Create: `app/tracker/alembic/script.py.mako`
- Create: `app/tracker/alembic/versions/0001_legacy_baseline.py`
- Create: `app/tracker/migrations.py`
- Test: `tests/unit/test_migrations.py`

**Interfaces:**
- Consumes: `create_engine_for(settings: Settings) -> Engine` and the current four SQLModel tables.
- Produces: `upgrade_database(engine: Engine, revision: str = "head") -> None`; `init_db(engine)`
  delegates to it.

- [ ] **Step 1: Write failing fresh/legacy migration tests**

```python
def test_upgrade_database_builds_fresh_schema(settings):
    engine = create_engine_for(settings)
    upgrade_database(engine)
    assert set(inspect(engine).get_table_names()) >= {
        "alembic_version", "joblead", "applicationpacketrow", "auditevent", "schemaversion"
    }
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def test_upgrade_database_adopts_and_backs_up_legacy_schema(settings):
    engine = create_engine_for(settings)
    upgrade_database(engine, revision="0001_legacy_baseline")
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE alembic_version")
    with Session(engine) as session:
        session.add(JobLead(source="manual", description_raw="raw", description_clean="clean"))
        session.commit()
    upgrade_database(engine)
    backups = list(settings.data_dir.glob("test.db.pre-alembic-*.bak"))
    assert len(backups) == 1
    assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600
    with Session(engine) as session:
        assert session.exec(select(JobLead)).one().description_clean == "clean"


def test_upgrade_rejects_unknown_unversioned_schema(settings):
    engine = create_engine_for(settings)
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE mystery (id INTEGER PRIMARY KEY)")
    with pytest.raises(UnknownLegacySchema):
        upgrade_database(engine)


def test_upgrade_rejects_legacy_table_with_missing_column(settings):
    engine = create_engine_for(settings)
    create_exact_legacy_schema(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE joblead DROP COLUMN description_clean")
    with pytest.raises(UnknownLegacySchema):
        upgrade_database(engine)


def test_backup_failure_aborts_before_stamp(settings, monkeypatch):
    engine = create_engine_for(settings)
    create_exact_legacy_schema(engine)
    monkeypatch.setattr("app.tracker.migrations._backup_sqlite_database",
                        lambda _: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        upgrade_database(engine)
    assert "alembic_version" not in inspect(engine).get_table_names()
```

- [ ] **Step 2: Run the tests and confirm the missing migration API**

Run: `.venv/bin/pytest tests/unit/test_migrations.py -v`

Expected: collection fails because `app.tracker.migrations` does not exist.

- [ ] **Step 3: Add the Alembic runtime dependency**

```toml
dependencies = [
    "alembic>=1.13,<2",
    "anthropic>=0.40",
    "jinja2>=3.1",
    "pydantic>=2.7",
    "pydantic-settings>=2.2",
    "pyyaml>=6.0",
    "sqlmodel>=0.0.22",
    "trafilatura>=1.12",
]
```

- [ ] **Step 4: Install the migration dependency in the worktree environment**

Run: `.venv/bin/pip install -e ".[dev]"`

Expected: the editable install succeeds and `.venv/bin/alembic --version` reports Alembic 1.x.

- [ ] **Step 5: Configure Alembic against SQLModel metadata**

`alembic.ini` must set `script_location = app/tracker/alembic`. In `env.py`, import
`app.tracker.models` before assigning `target_metadata = SQLModel.metadata`, prefer the
`ALEMBIC_DATABASE_URL` environment variable over the configured URL, and use
`render_as_batch=True` for SQLite migrations.

```python
def run_migrations_online() -> None:
    supplied_connection = config.attributes.get("connection")
    if supplied_connection is not None:
        _run_migrations(supplied_connection)
        return
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        _run_migrations(connection)


def _run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=SQLModel.metadata,
        render_as_batch=connection.dialect.name == "sqlite",
    )
    with context.begin_transaction():
        context.run_migrations()
```

- [ ] **Step 6: Create the exact legacy baseline migration**

Generate the migration from the current four-table SQLModel metadata against an empty database:

```bash
ALEMBIC_DATABASE_URL=sqlite:///:memory: .venv/bin/alembic revision --autogenerate \
  --rev-id 0001_legacy_baseline -m "legacy baseline"
```

Review the generated file against `app/tracker/models.py`. It must create `joblead`,
`applicationpacketrow`, `auditevent`, and `schemaversion`; preserve every JSON and nullable column;
create the packet foreign key and existing indexes; insert `schemaversion(id=1, version=1)`; and
drop tables in reverse dependency order on downgrade. Run the migration test after editing the
generated file; the fresh-schema table/row assertions are the executable completeness check.

- [ ] **Step 7: Implement safe migration adoption and upgrade**

```python
class UnknownLegacySchema(RuntimeError):
    pass


def _alembic_config(engine: Engine) -> Config:
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", engine.url.render_as_string(hide_password=False))
    return config


def _run_alembic(connection: Connection, revision: str) -> None:
    config = _alembic_config(connection.engine)
    config.attributes["connection"] = connection
    command.upgrade(config, revision)


def upgrade_database(engine: Engine, revision: str = "head") -> None:
    config = _alembic_config(engine)
    tables = set(inspect(engine).get_table_names())
    legacy_tables = {"joblead", "applicationpacketrow", "auditevent", "schemaversion"}
    unversioned = tables - {"alembic_version"}
    if "alembic_version" not in tables and unversioned and unversioned != legacy_tables:
        raise UnknownLegacySchema(sorted(unversioned))
    if unversioned == legacy_tables and "alembic_version" not in tables:
        _verify_legacy_schema_fingerprint(engine)
        with engine.connect() as connection:
            result = connection.exec_driver_sql("PRAGMA integrity_check").scalar_one()
            if result != "ok":
                raise DatabaseIntegrityError(result)
        _backup_sqlite_database(engine)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        if unversioned == legacy_tables and "alembic_version" not in tables:
            command.stamp(config, "0001_legacy_baseline")
        command.upgrade(config, revision)
```

`_verify_legacy_schema_fingerprint` derives the expected signature from the immutable baseline
revision in an isolated in-memory database, then compares exact tables, column name/type/nullability/
default/primary-key values, indexes, unique constraints, and foreign keys:

```python
LEGACY_BASELINE_REVISION = "0001_legacy_baseline"
LEGACY_TABLES = frozenset({"joblead", "applicationpacketrow", "auditevent", "schemaversion"})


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
    with baseline.begin() as connection:
        _run_alembic(connection, LEGACY_BASELINE_REVISION)
    expected = _schema_fingerprint(baseline, LEGACY_TABLES)
    actual = _schema_fingerprint(engine, LEGACY_TABLES)
    if actual != expected:
        raise UnknownLegacySchema("unversioned database does not match the legacy baseline")
```

Any missing, added, or drifted element raises before backup or stamp.

`_backup_sqlite_database` must use `sqlite3.Connection.backup`, reserve a collision-safe timestamp
plus UUID filename with `os.open(..., os.O_CREAT | os.O_EXCL, 0o600)`, enforce and verify mode `0600`,
and no-op for `:memory:` or non-SQLite engines. Any backup or permission failure propagates before
stamping or upgrading.

- [ ] **Step 8: Replace `create_all` startup with migrations and enable SQLite foreign keys**

```python
def init_db(engine: Engine) -> None:
    upgrade_database(engine)
```

In `create_engine_for`, register a SQLite connection listener before the engine is first used:

```python
def _enable_sqlite_foreign_keys(dbapi_connection: object, _: object) -> None:
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


engine = create_engine(url, echo=False)
if engine.dialect.name == "sqlite":
    event.listen(engine, "connect", _enable_sqlite_foreign_keys)
return engine
```

Add a test that a fresh connection returns `1` for `PRAGMA foreign_keys` and rejects an
`ApplicationPacketRow` whose `job_lead_id` does not exist.

- [ ] **Step 9: Verify migration and existing tracker behavior**

Run: `.venv/bin/pytest tests/unit/test_migrations.py tests/unit/test_repository.py tests/integration/test_cli.py -v`

Expected: all pass; a legacy row survives adoption and a fresh database reaches the baseline head.

- [ ] **Step 10: Commit**

```bash
git add pyproject.toml alembic.ini app/tracker/db.py app/tracker/migrations.py \
  app/tracker/alembic tests/unit/test_migrations.py
git commit -m "feat(db): bootstrap Alembic migrations"
```

### Task 2: Add the Minimal Recruiter Persistence Schema

**Files:**
- Modify: `app/tracker/alembic/env.py`
- Create: `app/tracker/recruiter_models.py`
- Create: `app/tracker/alembic/versions/0002_recruiter_slice.py`
- Test: `tests/unit/test_recruiter_models.py`

**Interfaces:**
- Consumes: Alembic head `0001_legacy_baseline` and existing `JobLead` rows.
- Produces: `SourceDefinition`, `SourceSubscription`, `ScanInvocation`, `ScanRun`, `SourcePosting`,
  `PostingSnapshot`, `JobLeadSourceLink`, `ScanObservation`, `AnalysisFinding`,
  `AnalysisFindingInput`, and `OutboxEvent` SQLModel tables.

- [ ] **Step 1: Write failing schema and uniqueness tests**

```python
def test_recruiter_schema_is_at_head(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    assert set(inspect(engine).get_table_names()) >= {
        "source_definition", "source_subscription", "scan_invocation", "scan_run",
        "source_posting", "posting_snapshot", "job_lead_source_link", "scan_observation",
        "analysis_finding", "analysis_finding_input", "outbox_event",
    }


def test_snapshot_and_finding_identity_is_unique(session):
    session.add_all([snapshot(), snapshot()])
    with pytest.raises(IntegrityError):
        session.commit()
```

The two `snapshot()` rows use the same `(source_posting_id, original_content_hash)`. Add the equivalent
assertion for duplicate `AnalysisFinding.analysis_key`.

- [ ] **Step 2: Run the tests and confirm the tables are absent**

Run: `.venv/bin/pytest tests/unit/test_recruiter_models.py -v`

Expected: FAIL because the recruiter models and tables do not exist.

- [ ] **Step 3: Define full UUID and UTC helpers plus recruiter models**

```python
def new_uuid() -> str:
    return str(uuid.uuid4())


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SourceDefinition(SQLModel, table=True):
    __tablename__ = "source_definition"
    id: str = Field(primary_key=True)
    adapter_kind: str
    adapter_version: str
    config_schema_version: str
    display_name: str
    credibility_tier: str
    access_method: str
    source_url: str | None = None
    policy_terms_url: str | None = None
    enabled: bool = False
    config_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    retained_fields: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    policy_reviewed_at: datetime | None = None
    policy_review_expires_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)


class SourceSubscription(SQLModel, table=True):
    __tablename__ = "source_subscription"
    id: str = Field(primary_key=True)
    source_definition_id: str = Field(foreign_key="source_definition.id", index=True)
    name: str
    query_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    enabled: bool = False
    created_at: datetime = Field(default_factory=utc_now)


class ScanInvocation(SQLModel, table=True):
    __tablename__ = "scan_invocation"
    id: str = Field(default_factory=new_uuid, primary_key=True)
    trigger: str
    status: str = "running"
    started_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = None
    counts: dict[str, int] = Field(default_factory=dict, sa_column=Column(JSON))
    error_summary: str | None = None


class ScanRun(SQLModel, table=True):
    __tablename__ = "scan_run"
    id: str = Field(default_factory=new_uuid, primary_key=True)
    invocation_id: str = Field(foreign_key="scan_invocation.id", index=True)
    subscription_id: str = Field(foreign_key="source_subscription.id", index=True)
    status: str = "running"
    adapter_version: str
    config_schema_version: str
    started_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = None
    counts: dict[str, int] = Field(default_factory=dict, sa_column=Column(JSON))
    error_summary: str | None = None


class SourcePosting(SQLModel, table=True):
    __tablename__ = "source_posting"
    __table_args__ = (UniqueConstraint("source_definition_id", "external_id"),)
    id: str = Field(default_factory=new_uuid, primary_key=True)
    source_definition_id: str = Field(foreign_key="source_definition.id", index=True)
    external_id: str
    canonical_url: str
    direct_url: str | None = None
    availability: str = "open"
    first_seen_at: datetime = Field(default_factory=utc_now)
    last_seen_at: datetime = Field(default_factory=utc_now)


class PostingSnapshot(SQLModel, table=True):
    __tablename__ = "posting_snapshot"
    __table_args__ = (UniqueConstraint("source_posting_id", "original_content_hash"),)
    id: str = Field(default_factory=new_uuid, primary_key=True)
    source_posting_id: str = Field(foreign_key="source_posting.id", index=True)
    redacted_text: str
    normalized_text: str
    sanitized_payload: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    original_content_hash: str
    stored_content_hash: str
    fetched_at: datetime
    created_at: datetime = Field(default_factory=utc_now)


class JobLeadSourceLink(SQLModel, table=True):
    __tablename__ = "job_lead_source_link"
    job_lead_id: str = Field(primary_key=True, foreign_key="joblead.id")
    source_posting_id: str = Field(
        foreign_key="source_posting.id", unique=True, index=True
    )
    current_snapshot_id: str = Field(foreign_key="posting_snapshot.id", index=True)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class ScanObservation(SQLModel, table=True):
    __tablename__ = "scan_observation"
    __table_args__ = (UniqueConstraint("scan_run_id", "source_posting_id"),)
    id: str = Field(default_factory=new_uuid, primary_key=True)
    scan_run_id: str = Field(foreign_key="scan_run.id", index=True)
    source_posting_id: str = Field(foreign_key="source_posting.id", index=True)
    posting_snapshot_id: str | None = Field(default=None, foreign_key="posting_snapshot.id")
    external_id: str
    outcome: str
    observed_at: datetime = Field(default_factory=utc_now)
    error_summary: str | None = None


class AnalysisFinding(SQLModel, table=True):
    __tablename__ = "analysis_finding"
    id: str = Field(default_factory=new_uuid, primary_key=True)
    analysis_key: str = Field(unique=True, index=True)
    posting_snapshot_id: str | None = Field(default=None, foreign_key="posting_snapshot.id", index=True)
    job_lead_id: str | None = Field(default=None, foreign_key="joblead.id", index=True)
    kind: str = "job.prescreen"
    producer_key: str
    producer_version: str
    output_schema_version: str
    config_hash: str | None = None
    deterministic: bool = True
    input_manifest: dict[str, Any] = Field(sa_column=Column(JSON))
    payload: dict[str, Any] = Field(sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utc_now)


class AnalysisFindingInput(SQLModel, table=True):
    __tablename__ = "analysis_finding_input"
    __table_args__ = (UniqueConstraint("analysis_finding_id", "position"),)
    id: str = Field(default_factory=new_uuid, primary_key=True)
    analysis_finding_id: str = Field(foreign_key="analysis_finding.id", index=True)
    position: int
    subject_type: str
    subject_id: str
    content_hash: str


class OutboxEvent(SQLModel, table=True):
    __tablename__ = "outbox_event"
    id: str = Field(default_factory=new_uuid, primary_key=True)
    schema_version: str = "1"
    event_type: str
    aggregate_type: str
    aggregate_id: str
    aggregate_hash: str
    allowlist_class: str = "job_public"
    payload: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    state: str = "pending"
    attempts: int = 0
    created_at: datetime = Field(default_factory=utc_now)
    delivered_at: datetime | None = None
```

Keep the legacy `JobLead` table unchanged. `JobLeadSourceLink` is the one-to-one recruiter
projection: its primary key permits one source link per lead, its unique `source_posting_id`
permits one lead per posting, and `current_snapshot_id` advances without rewriting evidence.

- [ ] **Step 4: Import all model metadata in Alembic and create migration 0002**

`env.py` must import both model modules. Generate migration 0002 against a database upgraded to
revision 0001, then inspect the generated operations before running the tests:

```bash
plan_db_dir="$(mktemp -d /tmp/job-huntress-plan.XXXXXX)"
plan_db_url="sqlite:///$plan_db_dir/plan.db"
ALEMBIC_DATABASE_URL="$plan_db_url" .venv/bin/alembic upgrade 0001_legacy_baseline
ALEMBIC_DATABASE_URL="$plan_db_url" .venv/bin/alembic revision --autogenerate \
  --rev-id 0002_recruiter_slice -m "recruiter slice"
```

The migration must create the eleven explicit snake-case tables and their constraints without
altering or batch-rebuilding `joblead`. Its downgrade removes only the new tables in reverse
dependency order. Add an upgrade/downgrade test whose legacy database contains both a `JobLead` and
an `ApplicationPacketRow`; both rows must survive the round trip unchanged.

- [ ] **Step 5: Verify schema, uniqueness, and old tests**

Run: `.venv/bin/pytest tests/unit/test_recruiter_models.py tests/unit/test_repository.py -v`

Expected: all pass, including unique snapshot/finding identity and legacy `JobLead` round trips.

- [ ] **Step 6: Commit**

```bash
git add app/tracker/recruiter_models.py app/tracker/alembic \
  tests/unit/test_recruiter_models.py
git commit -m "feat(db): add recruiter evidence schema"
```

### Task 3: Define Connector and Source-Sanitization Contracts

**Files:**
- Create: `app/sources/__init__.py`
- Create: `app/sources/contracts.py`
- Create: `app/security/secret_fields.py`
- Create: `app/security/source_policy.py`
- Create: `app/security/posting_sanitizer.py`
- Test: `tests/unit/test_source_contracts.py`
- Test: `tests/unit/test_source_policy.py`
- Test: `tests/unit/test_posting_sanitizer.py`

**Interfaces:**
- Consumes: `app.security.pii_redaction.redact(text: str) -> str`.
- Produces: `SourceConnector`, immutable scan DTOs, `validate_source_policy`, and
  `sanitize_posting` for every connector implementation.

- [ ] **Step 1: Write failing contract and boundary tests**

```python
class StructuralConnector:
    source_id = "structural"
    version = "1.0.0"
    config_schema_version = "1"
    capabilities = SourceCapabilities()

    def validate(self, config: SourceConfig) -> None:
        return None

    def scan(self, request: ScanRequest, checkpoint: SourceCheckpoint | None) -> ScanPage:
        return ScanPage(items=(), exhausted=True)


def test_source_connector_requires_version_provenance():
    connector: SourceConnector = StructuralConnector()
    assert connector.source_id == "structural"
    assert connector.version == "1.0.0"
    assert connector.config_schema_version == "1"


def test_sanitizer_drops_secrets_and_redacts_contact_pii():
    item = posting(
        canonical_url="https://jobs.example/1?utm_source=x&token=secret&lang=en",
        raw_text="Email recruiter@example.com or call 864-555-1234",
        raw_payload={
            "department": {"name": "QA", "accessToken": "secret"},
            "signature": "secret",
            "email": "recruiter@example.com",
        },
    )
    result = sanitize_posting(item, retained_fields=frozenset({"department"}))
    assert result.canonical_url == "https://jobs.example/1?lang=en"
    assert result.redacted_text == "Email [EMAIL] or call [PHONE]"
    assert result.sanitized_payload == {"department": {"name": "QA"}}
    assert "secret" not in result.model_dump_json()


def test_policy_rejects_expired_or_unsupported_access():
    with pytest.raises(SourcePolicyError):
        validate_source_policy(SourcePolicy(
            access_method=AccessMethod.PERMITTED_PUBLIC_PAGE,
            policy_terms_url="https://example.com/terms",
            reviewed_at=UTC_NOW - timedelta(days=60),
            review_expires_at=UTC_NOW - timedelta(days=1),
        ), now=UTC_NOW)
```

Add parameterized cases for a missing production expiry, a future `reviewed_at`, expiry at/before
review time, and retained names `api_key`, `accessToken`, `Authorization`, and `cookie`. Add URL
cases for mixed-case/nested secret keys and `https://user:password@example.com/job`.

- [ ] **Step 2: Run tests and confirm the contracts are missing**

Run:

```bash
.venv/bin/pytest tests/unit/test_source_contracts.py tests/unit/test_source_policy.py \
  tests/unit/test_posting_sanitizer.py -v
```

Expected: collection fails because `app.sources.contracts` and the policy/sanitizer modules do not exist.

- [ ] **Step 3: Define immutable connector DTOs and the protocol**

```python
class SourceCapabilities(BaseModel):
    model_config = ConfigDict(frozen=True)
    supports_pagination: bool = False
    supports_incremental: bool = False


class SourceConfig(BaseModel):
    model_config = ConfigDict(frozen=True)
    options: dict[str, JsonValue] = Field(default_factory=dict)


class ScanRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    subscription_id: str
    config: SourceConfig
    page_size: int = Field(default=100, ge=1, le=100)


class SourceCheckpoint(BaseModel):
    model_config = ConfigDict(frozen=True)
    cursor: str


class DiscoveredPosting(BaseModel):
    model_config = ConfigDict(frozen=True)
    external_id: str
    canonical_url: str
    direct_url: str | None = None
    title: str | None = None
    company: str | None = None
    raw_text: str
    raw_payload: dict[str, JsonValue] = Field(default_factory=dict)
    fetched_at: datetime


class ScanPage(BaseModel):
    model_config = ConfigDict(frozen=True)
    items: tuple[DiscoveredPosting, ...]
    next_cursor: str | None = None
    exhausted: bool
    response_metadata: dict[str, JsonValue] = Field(default_factory=dict)


@runtime_checkable
class SourceConnector(Protocol):
    source_id: str
    version: str
    config_schema_version: str
    capabilities: SourceCapabilities

    def validate(self, config: SourceConfig) -> None: ...
    def scan(self, request: ScanRequest, checkpoint: SourceCheckpoint | None) -> ScanPage: ...
```

- [ ] **Step 4: Implement explicit source-policy validation**

```python
class AccessMethod(str, Enum):
    DEMO = "demo"
    OFFICIAL_API = "official_api"
    APPROVED_FEED = "approved_feed"
    LICENSED_AGGREGATOR = "licensed_aggregator"
    PERMITTED_PUBLIC_PAGE = "permitted_public_page"


class SourcePolicy(BaseModel):
    model_config = ConfigDict(frozen=True)
    access_method: AccessMethod
    policy_terms_url: str | None = None
    reviewed_at: datetime
    review_expires_at: datetime | None = None
    retained_fields: frozenset[str] = frozenset()


def validate_source_policy(policy: SourcePolicy, *, now: datetime) -> None:
    if policy.access_method is not AccessMethod.DEMO and not policy.policy_terms_url:
        raise SourcePolicyError("production sources require a policy/terms URL")
    if policy.reviewed_at > now:
        raise SourcePolicyError("source policy review cannot be in the future")
    if policy.access_method is not AccessMethod.DEMO and policy.review_expires_at is None:
        raise SourcePolicyError("production source policy reviews require an expiry")
    if policy.review_expires_at is not None:
        if policy.review_expires_at <= policy.reviewed_at:
            raise SourcePolicyError("source policy expiry must follow its review")
        if policy.review_expires_at <= now:
            raise SourcePolicyError("source policy review has expired")
    if any(is_secret_field(name) for name in policy.retained_fields):
        raise SourcePolicyError("secret-like fields cannot be retained")


class SourcePolicyError(ValueError):
    pass
```

There is deliberately no authenticated-scraping or CAPTCHA access method.

`secret_fields.py` defines the shared deny policy used by policy validation, payload recursion, and
URL cleaning:

```python
_SECRET_NAMES = frozenset({
    "apikey", "accesstoken", "refreshtoken", "auth", "authorization", "cookie",
    "key", "password", "secret", "signature", "token",
})
_SECRET_SUFFIXES = ("accesskey", "apikey", "password", "privatekey", "secret", "signature", "token")
_SECRET_PREFIXES = ("authorization", "bearer")


def is_secret_field(name: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", name.casefold())
    return (
        normalized in _SECRET_NAMES
        or normalized.endswith(_SECRET_SUFFIXES)
        or normalized.startswith(_SECRET_PREFIXES)
    )
```

- [ ] **Step 5: Implement canonical URL and payload sanitization**

```python
class SanitizedPosting(BaseModel):
    model_config = ConfigDict(frozen=True)
    external_id: str
    canonical_url: str
    direct_url: str | None
    title: str | None
    company: str | None
    redacted_text: str
    normalized_text: str
    sanitized_payload: dict[str, JsonValue]
    original_content_hash: str
    stored_content_hash: str
    fetched_at: datetime


def sanitize_posting(
    posting: DiscoveredPosting, *, retained_fields: frozenset[str]
) -> SanitizedPosting:
    redacted_text = redact(posting.raw_text)
    payload = {
        key: _sanitize_json(posting.raw_payload[key])
        for key in sorted(retained_fields & posting.raw_payload.keys())
        if not is_secret_field(key)
    }
    return SanitizedPosting(
        external_id=posting.external_id,
        canonical_url=_clean_url(posting.canonical_url),
        direct_url=_clean_url(posting.direct_url) if posting.direct_url else None,
        title=redact(posting.title) if posting.title else None,
        company=redact(posting.company) if posting.company else None,
        redacted_text=redacted_text,
        normalized_text="\n".join(line.rstrip() for line in redacted_text.splitlines()).strip(),
        sanitized_payload=payload,
        original_content_hash=_content_hash({
            "text": posting.raw_text, "payload": posting.raw_payload
        }),
        stored_content_hash=_content_hash({
            "text": redacted_text, "payload": payload
        }),
        fetched_at=posting.fetched_at,
    )


def _sanitize_json(value: JsonValue) -> JsonValue:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [_sanitize_json(item) for item in value]
    if isinstance(value, dict):
        return {
            key: _sanitize_json(item)
            for key, item in value.items()
            if not is_secret_field(key) and not key.casefold().startswith("utm_")
        }
    return value


def _clean_url(value: str) -> str:
    parts = urlsplit(value)
    if parts.username is not None or parts.password is not None:
        raise UnsafeSourceUrl("URL userinfo is prohibited")
    safe_query = [
        (key, item)
        for key, item in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_")
        and not is_secret_field(key)
    ]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path,
                       urlencode(sorted(safe_query)), ""))


def _content_hash(value: JsonValue) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(encoded.encode()).hexdigest()
```

`_clean_url` removes fragments and case-insensitive `utm_*`, `token`, `key`, `signature`, and
`auth` query parameters while preserving and sorting non-secret parameters.

- [ ] **Step 6: Verify contracts and sanitization**

Run:

```bash
.venv/bin/pytest tests/unit/test_source_contracts.py tests/unit/test_source_policy.py \
  tests/unit/test_posting_sanitizer.py tests/unit/test_pii_redaction.py -v
```

Expected: all pass; stored text/payload/URLs contain neither contact PII nor secret parameters.

- [ ] **Step 7: Commit**

```bash
git add app/sources app/security/source_policy.py app/security/posting_sanitizer.py \
  tests/unit/test_source_contracts.py tests/unit/test_source_policy.py \
  tests/unit/test_posting_sanitizer.py
git commit -m "feat(sources): define safe connector contracts"
```

### Task 4: Extract Reusable Deterministic Posting Analysis

**Files:**
- Create: `app/domain/content_hash.py`
- Create: `app/domain/analysis.py`
- Create: `app/services/analyze_posting.py`
- Modify: `app/services/import_job.py`
- Test: `tests/unit/test_analyze_posting.py`
- Test: `tests/integration/test_services.py`

**Interfaces:**
- Consumes: `RawSource`, `ScoringRules`, and immutable `ResumeVariant` values.
- Produces: `canonical_json_hash(value)`, `FindingDraft`, `AnalyzedPosting`, and
  `analyze_posting(...)`; legacy `import_and_score(...)` keeps its current signature.

- [ ] **Step 1: Write failing deterministic-analysis tests**

```python
def test_analyze_posting_returns_four_versioned_finding_drafts(rules, variants):
    result = analyze_posting(RawSource(source="demo", raw_text=POSTING), rules, variants)
    assert [finding.kind for finding in result.findings] == [
        "job.parsed", "job.fit", "job.risk", "resume.variant"
    ]
    assert result.lead.fit_score == result.fit.total


def test_canonical_json_hash_is_key_order_independent():
    assert canonical_json_hash({"b": 2, "a": 1}) == canonical_json_hash({"a": 1, "b": 2})


def test_analysis_is_deterministic(rules, variants):
    first = analyze_posting(RawSource(source="demo", raw_text=POSTING), rules, variants)
    second = analyze_posting(RawSource(source="demo", raw_text=POSTING), rules, variants)
    assert first.model_dump(exclude={"lead": {"id"}}) == second.model_dump(exclude={"lead": {"id"}})
```

- [ ] **Step 2: Run tests and confirm the analyzer is missing**

Run: `.venv/bin/pytest tests/unit/test_analyze_posting.py -v`

Expected: collection fails because `app.services.analyze_posting` does not exist.

- [ ] **Step 3: Define immutable analysis drafts**

```python
class FindingDraft(BaseModel):
    model_config = ConfigDict(frozen=True)
    kind: str
    producer_key: str
    producer_version: str
    output_schema_version: str = "1"
    config_hash: str | None = None
    payload: dict[str, JsonValue]


class AnalyzedPosting(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)
    parsed_job: ParsedJob
    fit: FitResult
    risk: RedFlagResult
    variant: VariantChoice
    lead: JobLead
    findings: tuple[FindingDraft, ...]
```

- [ ] **Step 4: Implement one deterministic composition function**

```python
def analyze_posting(
    raw: RawSource,
    rules: ScoringRules,
    variants: tuple[ResumeVariant, ...],
    *,
    company: str | None = None,
    role_title: str | None = None,
) -> AnalyzedPosting:
    parsed = parse_job(raw, rules)
    parsed = parsed.model_copy(update={
        "company": company if company is not None else parsed.company,
        "role_title": role_title if role_title is not None else parsed.role_title,
    })
    fit = score_job(parsed, rules)
    risk = detect_red_flags(parsed, fit, rules)
    variant = select_variant(parsed, fit, variants)
    lead = _build_lead(raw, parsed, fit, risk, variant)
    return AnalyzedPosting(
        parsed_job=parsed,
        fit=fit,
        risk=risk,
        variant=variant,
        lead=lead,
        findings=_finding_drafts(parsed, fit, risk, variant, rules, variants),
    )


def _build_lead(
    raw: RawSource,
    parsed: ParsedJob,
    fit: FitResult,
    risk: RedFlagResult,
    variant: VariantChoice,
) -> JobLead:
    matched = sorted({term for component in fit.components for term in component.matched_terms})
    return JobLead(
        source=raw.source,
        source_url=raw.source_url,
        role_title=parsed.role_title,
        company=parsed.company,
        location=parsed.location,
        remote_status=parsed.remote_status.value,
        contract_type=parsed.contract_type.value,
        compensation_text=parsed.compensation.text,
        min_hourly_rate=parsed.compensation.min_hourly,
        max_hourly_rate=parsed.compensation.max_hourly,
        annual_salary_min=parsed.compensation.annual_min,
        annual_salary_max=parsed.compensation.annual_max,
        description_raw=parsed.description_raw,
        description_clean=parsed.description_clean,
        fit_score=fit.total,
        fit_grade=fit.grade.value,
        resume_variant=variant.variant_id,
        risk_level=risk.risk_level.value,
        red_flags=risk.red_flags,
        matched_keywords=matched,
        score_breakdown=[component.model_dump(mode="json") for component in fit.components],
    )


def _finding_drafts(
    parsed: ParsedJob,
    fit: FitResult,
    risk: RedFlagResult,
    variant: VariantChoice,
    rules: ScoringRules,
    variants: tuple[ResumeVariant, ...],
) -> tuple[FindingDraft, ...]:
    rules_hash = canonical_json_hash(rules.model_dump(mode="json"))
    variants_hash = canonical_json_hash([item.model_dump(mode="json") for item in variants])
    return (
        FindingDraft(kind="job.parsed", producer_key="rules.job_parser",
                     producer_version="1.0.0", payload=parsed.model_dump(mode="json")),
        FindingDraft(kind="job.fit", producer_key="rules.fit_score",
                     producer_version="1.0.0", config_hash=rules_hash,
                     payload=fit.model_dump(mode="json")),
        FindingDraft(kind="job.risk", producer_key="rules.red_flags",
                     producer_version="1.0.0", config_hash=rules_hash,
                     payload=risk.model_dump(mode="json")),
        FindingDraft(kind="resume.variant", producer_key="rules.resume_variant",
                     producer_version="1.0.0", config_hash=variants_hash,
                     payload=variant.model_dump(mode="json")),
    )
```

`canonical_json_hash` serializes with `json.dumps(value, sort_keys=True, separators=(",", ":"),
default=str)` and returns the full SHA-256 hex digest.

- [ ] **Step 5: Refactor the legacy import service to call the analyzer**

Replace its direct parse/score/risk/variant calls with:

```python
analysis = analyze_posting(raw, rules, load_variants())
existing = find_existing(repo, analysis.parsed_job, raw.source_url)
if existing is not None:
    audit.record(EventType.JOB_IMPORTED, job_lead_id=existing.id, source=raw.source, duplicate=True)
    return existing
saved = repo.add(analysis.lead)
```

Keep all existing audit calls and the unused `provider` argument for compatibility.

- [ ] **Step 6: Verify exact legacy parity and deterministic grades**

Run:

```bash
.venv/bin/pytest tests/unit/test_analyze_posting.py tests/integration/test_services.py \
  tests/regression/test_golden_scores.py -v
```

Expected: all pass; the refactor does not change any stored score, risk, or variant.

- [ ] **Step 7: Commit**

```bash
git add app/domain/content_hash.py app/domain/analysis.py app/services/analyze_posting.py \
  app/services/import_job.py tests/unit/test_analyze_posting.py tests/integration/test_services.py
git commit -m "refactor(scoring): share deterministic posting analysis"
```

### Task 5: Add the Explicit Registry and Offline Demo Connector

**Files:**
- Create: `app/sources/registry.py`
- Create: `app/sources/demo.py`
- Create: `app/sources/assets/__init__.py`
- Create: `app/sources/assets/demo-a.txt`
- Create: `app/sources/assets/demo-b.txt`
- Create: `app/sources/assets/demo-d.txt`
- Test: `tests/unit/test_demo_connector.py`

**Interfaces:**
- Consumes: source contracts from Task 3 and analysis from Task 4.
- Produces: `ConnectorRegistry`, `DemoConnector`, `DEMO_SOURCE_ID`, and stable `demo-a`, `demo-b`,
  `demo-d` items.

- [ ] **Step 1: Write failing registry/demo tests**

```python
def test_demo_connector_is_versioned_and_offline(monkeypatch):
    monkeypatch.setattr(socket, "create_connection", fail_on_network)
    connector = DemoConnector(clock=lambda: FIXED_NOW)
    page = connector.scan(ScanRequest(subscription_id="demo-default", config=SourceConfig()), None)
    assert (connector.source_id, connector.version, connector.config_schema_version) == (
        "demo", "1.0.0", "1"
    )
    assert [item.external_id for item in page.items] == ["demo-a", "demo-b", "demo-d"]
    assert page.exhausted is True


def test_registry_rejects_duplicate_ids():
    registry = ConnectorRegistry()
    registry.register(DemoConnector())
    with pytest.raises(DuplicateConnectorError):
        registry.register(DemoConnector())
```

- [ ] **Step 2: Run tests and confirm the connector is missing**

Run: `.venv/bin/pytest tests/unit/test_demo_connector.py -v`

Expected: collection fails because `DemoConnector` and `ConnectorRegistry` do not exist.

- [ ] **Step 3: Add packaged demo texts with proven grades**

Create the package assets by copying the exact bytes of these existing fixtures:

```text
tests/fixtures/jobs/ai_qa_engineer.txt -> app/sources/assets/demo-a.txt
tests/fixtures/jobs/senior_sdet.txt -> app/sources/assets/demo-b.txt
tests/fixtures/jobs/out_of_location.txt -> app/sources/assets/demo-d.txt
```

The golden corpus fixes their scores at 100/A, 77/B, and 18/D. Add a test that loads each connector
item through `analyze_posting` and asserts exactly `["A", "B", "D"]`.

- [ ] **Step 4: Implement an explicit registry**

```python
class ConnectorRegistry:
    def __init__(self) -> None:
        self._connectors: dict[str, SourceConnector] = {}

    def register(self, connector: SourceConnector) -> None:
        if connector.source_id in self._connectors:
            raise DuplicateConnectorError(connector.source_id)
        self._connectors[connector.source_id] = connector

    def get(self, source_id: str) -> SourceConnector:
        try:
            return self._connectors[source_id]
        except KeyError as exc:
            raise UnknownConnectorError(source_id) from exc
```

- [ ] **Step 5: Implement the deterministic demo connector**

```python
class DemoConnector:
    source_id = "demo"
    version = "1.0.0"
    config_schema_version = "1"
    capabilities = SourceCapabilities(supports_pagination=False, supports_incremental=False)

    def __init__(self, clock: Callable[[], datetime] = utc_now) -> None:
        self._clock = clock

    def validate(self, config: SourceConfig) -> None:
        if config.options:
            raise InvalidSourceConfig("demo connector accepts no options")

    def scan(self, request: ScanRequest, checkpoint: SourceCheckpoint | None) -> ScanPage:
        self.validate(request.config)
        items = tuple(_load_demo_item(name, self._clock()) for name in ("demo-a", "demo-b", "demo-d"))
        return ScanPage(items=items, exhausted=True)
```

`_load_demo_item` uses `importlib.resources.files("app.sources.assets")`, assigns canonical URLs
`https://demo.invalid/jobs/<external-id>`, and supplies title/company values from the fixture headers.

- [ ] **Step 6: Verify offline behavior, identity, and grades**

Run: `.venv/bin/pytest tests/unit/test_demo_connector.py tests/regression/test_golden_scores.py -v`

Expected: all pass, no network function is called, and IDs/order/grades are stable.

- [ ] **Step 7: Commit**

```bash
git add app/sources/registry.py app/sources/demo.py app/sources/assets \
  tests/unit/test_demo_connector.py
git commit -m "feat(sources): add offline demo connector"
```

### Task 6: Add Flush-Only Repositories and `PostingUnitOfWork`

**Files:**
- Create: `app/tracker/recruiter_repository.py`
- Create: `app/tracker/uow.py`
- Test: `tests/unit/test_posting_uow.py`

**Interfaces:**
- Consumes: legacy `AuditEvent`/`JobLead` and all Task 2 recruiter models.
- Produces: focused repositories and `UnitOfWorkFactory = Callable[[], PostingUnitOfWork]`.
  No new repository method commits independently.

- [ ] **Step 1: Write failing transaction-boundary tests**

```python
def test_repositories_flush_without_committing(engine, uow_factory):
    with uow_factory() as uow:
        uow.sources.add_definition(source_definition())
        assert uow.sources.get_definition("demo") is not None
    with Session(engine) as verify:
        assert verify.get(SourceDefinition, "demo") is None


def test_uow_rolls_back_complete_posting_graph(engine, uow_factory):
    with pytest.raises(RuntimeError), uow_factory() as uow:
        add_complete_graph(uow)
        raise RuntimeError("failure injection")
    with Session(engine) as verify:
        for model in (SourcePosting, PostingSnapshot, ScanObservation, AnalysisFinding,
                      AnalysisFindingInput, JobLeadSourceLink, JobLead, AuditEvent, OutboxEvent):
            assert verify.exec(select(model)).all() == []


def test_uow_commit_persists_complete_posting_graph(engine, uow_factory):
    with uow_factory() as uow:
        add_complete_graph(uow)
        uow.commit()
    with Session(engine) as verify:
        assert len(verify.exec(select(PostingSnapshot)).all()) == 1
        assert len(verify.exec(select(OutboxEvent)).all()) == 1
```

- [ ] **Step 2: Run tests and confirm the repositories are missing**

Run: `.venv/bin/pytest tests/unit/test_posting_uow.py -v`

Expected: collection fails because `app.tracker.uow` does not exist.

- [ ] **Step 3: Implement focused flush-only repositories**

```python
class SourceRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_definition(self, source_id: str) -> SourceDefinition | None:
        return self.session.get(SourceDefinition, source_id)

    def get_subscription(self, subscription_id: str) -> SourceSubscription | None:
        return self.session.get(SourceSubscription, subscription_id)

    def list_enabled_subscriptions(self, source_id: str) -> list[SourceSubscription]:
        statement = select(SourceSubscription).where(
            SourceSubscription.source_definition_id == source_id,
            SourceSubscription.enabled.is_(True),
        )
        return list(self.session.exec(statement).all())

    def add_definition(self, row: SourceDefinition) -> SourceDefinition:
        self.session.add(row)
        self.session.flush()
        return row

    def add_subscription(self, row: SourceSubscription) -> SourceSubscription:
        self.session.add(row)
        self.session.flush()
        return row
```

Add `ScanRepository`, `PostingRepository`, `FindingRepository`, and `EventRepository` with these
exact method names and return types:

```python
def add_invocation(self, row: ScanInvocation) -> ScanInvocation: ...
def add_run(self, row: ScanRun) -> ScanRun: ...
def get_run(self, run_id: str) -> ScanRun | None: ...
def get_by_external_identity(self, source_id: str, external_id: str) -> SourcePosting | None: ...
def find_snapshot(self, posting_id: str, original_hash: str) -> PostingSnapshot | None: ...
def add_posting(self, row: SourcePosting) -> SourcePosting: ...
def add_snapshot(self, row: PostingSnapshot) -> PostingSnapshot: ...
def add_observation(self, row: ScanObservation) -> ScanObservation: ...
def add_lead(self, row: JobLead) -> JobLead: ...
def add_link(self, row: JobLeadSourceLink) -> JobLeadSourceLink: ...
def get_link_by_lead(self, lead_id: str) -> JobLeadSourceLink | None: ...
def save_link(self, row: JobLeadSourceLink) -> JobLeadSourceLink: ...
def get_lead_by_source_posting(self, posting_id: str) -> JobLead | None: ...
def save_lead(self, row: JobLead) -> JobLead: ...
def get_finding(self, analysis_key: str) -> AnalysisFinding | None: ...
def add_finding(
    self, row: AnalysisFinding, inputs: Sequence[AnalysisFindingInput]
) -> AnalysisFinding: ...
def add_audit(self, row: AuditEvent) -> AuditEvent: ...
def add_outbox(self, row: OutboxEvent) -> OutboxEvent: ...
```

Each add/save method performs only `session.add(...)` and `session.flush()`. Query methods issue a
`select`; `get_lead_by_source_posting` joins through `JobLeadSourceLink`, and no recruiter repository
imports or delegates to legacy `JobRepository`.

- [ ] **Step 4: Implement the unit of work as the sole transaction owner**

```python
class PostingUnitOfWork:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory
        self._committed = False

    def __enter__(self) -> Self:
        self._committed = False
        self.session = self._session_factory()
        self.sources = SourceRepository(self.session)
        self.scans = ScanRepository(self.session)
        self.postings = PostingRepository(self.session)
        self.findings = FindingRepository(self.session)
        self.events = EventRepository(self.session)
        return self

    def commit(self) -> None:
        self.session.commit()
        self._committed = True

    def rollback(self) -> None:
        self.session.rollback()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if exc_type is not None or not self._committed:
            self.rollback()
        self.session.close()
```

Expose `make_uow_factory(engine: Engine) -> UnitOfWorkFactory` using
`sessionmaker(bind=engine, class_=Session, expire_on_commit=False)`.

- [ ] **Step 5: Verify rollback from a fresh session and legacy compatibility**

Run: `.venv/bin/pytest tests/unit/test_posting_uow.py tests/unit/test_repository.py -v`

Expected: all pass. The existing test that intentionally locks legacy immediate audit commits stays unchanged.

- [ ] **Step 6: Commit**

```bash
git add app/tracker/recruiter_repository.py app/tracker/uow.py tests/unit/test_posting_uow.py
git commit -m "feat(db): add atomic posting unit of work"
```

### Task 7: Persist an Idempotent Demo Scan

**Files:**
- Create: `app/domain/events.py`
- Create: `app/services/event_rows.py`
- Create: `app/services/demo_source.py`
- Create: `app/services/scan_sources.py`
- Test: `tests/unit/test_outbox_payloads.py`
- Test: `tests/integration/test_demo_scan.py`

**Interfaces:**
- Consumes: `UnitOfWorkFactory`, `ConnectorRegistry`, `ScoringRules`, and loaded resume variants.
- Produces: `ensure_demo_source(...)`, `ScanTrigger`, `RunResult`, `ScanInvocationResult`, and
  `ScanService.run(subscription_ids, trigger)`.

- [ ] **Step 1: Write failing first-scan, replay, and failure-isolation tests**

```python
def test_demo_scan_persists_complete_provenance(scan_service, engine):
    result = scan_service.run(["demo-default"], ScanTrigger.DEMO)
    assert result.status == "succeeded"
    assert result.counts == {"observed": 3, "new": 3, "changed": 0, "unchanged": 0, "failed": 0}
    with Session(engine) as session:
        assert len(session.exec(select(SourcePosting)).all()) == 3
        assert len(session.exec(select(PostingSnapshot)).all()) == 3
        assert sorted(lead.fit_grade for lead in session.exec(select(JobLead)).all()) == ["A", "B", "D"]
        assert len(session.exec(select(AnalysisFinding)).all()) == 12


def test_second_demo_scan_adds_only_unchanged_observations(scan_service, engine):
    scan_service.run(["demo-default"], ScanTrigger.DEMO)
    second = scan_service.run(["demo-default"], ScanTrigger.DEMO)
    assert second.counts["unchanged"] == 3
    with Session(engine) as session:
        assert len(session.exec(select(ScanObservation)).all()) == 6
        assert len(session.exec(select(PostingSnapshot)).all()) == 3
        assert len(session.exec(select(JobLead)).all()) == 3
        assert len(session.exec(select(AnalysisFinding)).all()) == 12


def test_connector_failure_finishes_run_without_posting_rows(failing_service, engine):
    result = failing_service.run(["failing-default"], ScanTrigger.MANUAL)
    assert result.status == "failed"
    with Session(engine) as session:
        assert session.exec(select(ScanRun)).one().status == "failed"
        assert session.exec(select(SourcePosting)).all() == []
```

- [ ] **Step 2: Run tests and confirm the scan service is missing**

Run: `.venv/bin/pytest tests/integration/test_demo_scan.py -v`

Expected: collection fails because `app.services.scan_sources` does not exist.

- [ ] **Step 3: Implement idempotent demo source seeding**

```python
DEMO_SOURCE_ID = "demo"
DEMO_SUBSCRIPTION_ID = "demo-default"


def ensure_demo_source(uow_factory: UnitOfWorkFactory, *, now: datetime) -> str:
    with uow_factory() as uow:
        if uow.sources.get_definition(DEMO_SOURCE_ID) is None:
            uow.sources.add_definition(SourceDefinition(
                id=DEMO_SOURCE_ID,
                adapter_kind="demo",
                adapter_version="1.0.0",
                config_schema_version="1",
                display_name="Offline Demo",
                credibility_tier="official_board",
                access_method="demo",
                enabled=True,
                retained_fields=[],
                policy_reviewed_at=now,
            ))
        if uow.sources.get_subscription(DEMO_SUBSCRIPTION_ID) is None:
            uow.sources.add_subscription(SourceSubscription(
                id=DEMO_SUBSCRIPTION_ID,
                source_definition_id=DEMO_SOURCE_ID,
                name="Offline A/B/D demo",
                enabled=True,
            ))
        uow.commit()
    return DEMO_SUBSCRIPTION_ID
```

- [ ] **Step 4: Define field-allowlisted internal event drafts**

```python
class PostingObservedPayload(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    snapshot_id: str
    outcome: Literal["new", "changed", "unchanged"]


class StatusChangedPayload(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    source_posting_id: str | None
    previous: str
    current: str


class PostingObservedEventDraft(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    event_type: Literal["posting.observed"] = "posting.observed"
    aggregate_type: Literal["source_posting"] = "source_posting"
    aggregate_id: str
    aggregate_hash: str
    occurred_at: datetime
    payload: PostingObservedPayload


class StatusChangedEventDraft(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    event_type: Literal["job.status_changed"] = "job.status_changed"
    aggregate_type: Literal["job_lead"] = "job_lead"
    aggregate_id: str
    aggregate_hash: str
    occurred_at: datetime
    payload: StatusChangedPayload


PublicEventDraft = PostingObservedEventDraft | StatusChangedEventDraft


def posting_observed_event(
    *, posting_id: str, snapshot_id: str, snapshot_hash: str, outcome: str, now: datetime
) -> PostingObservedEventDraft:
    return PostingObservedEventDraft(
        aggregate_id=posting_id,
        aggregate_hash=snapshot_hash,
        occurred_at=now,
        payload=PostingObservedPayload(snapshot_id=snapshot_id, outcome=outcome),
    )


def status_changed_event(
    *, job_id: str, posting_id: str | None, previous: str, current: str, now: datetime
) -> StatusChangedEventDraft:
    return StatusChangedEventDraft(
        aggregate_id=job_id,
        aggregate_hash=canonical_json_hash({"job_id": job_id, "status": current}),
        occurred_at=now,
        payload=StatusChangedPayload(
            source_posting_id=posting_id, previous=previous, current=current
        ),
    )


```

`app/services/event_rows.py` owns the persistence mapping so the domain module never imports tracker
models:

```python
def outbox_row(draft: PublicEventDraft) -> OutboxEvent:
    payload = draft.payload.model_dump(mode="json")
    return OutboxEvent(
        event_type=draft.event_type,
        aggregate_type=draft.aggregate_type,
        aggregate_id=draft.aggregate_id,
        aggregate_hash=draft.aggregate_hash,
        payload={"occurred_at": draft.occurred_at.isoformat(), **payload},
    )
```

No event builder accepts posting text, notes, contact data, source payloads, or arbitrary keyword
arguments. `tests/unit/test_outbox_payloads.py` serializes drafts built beside sentinel email,
phone, note, token, and posting text values and proves none of those values appear.

- [ ] **Step 5: Define stable scan result schemas**

```python
class ScanTrigger(str, Enum):
    MANUAL = "manual"
    SCHEDULED = "scheduled"
    DEMO = "demo"


class RunResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    run_id: str
    source_id: str
    status: str
    counts: dict[str, int]


class ScanInvocationResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    invocation_id: str
    status: str
    runs: tuple[RunResult, ...]
    counts: dict[str, int]
```

- [ ] **Step 6: Implement durable run boundaries and per-posting transactions**

```python
class ScanService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        registry: ConnectorRegistry,
        rules: ScoringRules,
        variants: tuple[ResumeVariant, ...],
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._uow_factory = uow_factory
        self._registry = registry
        self._rules = rules
        self._variants = variants
        self._clock = clock

    def run(
        self, subscription_ids: Sequence[str], trigger: ScanTrigger
    ) -> ScanInvocationResult:
        invocation_id = self._start_invocation(subscription_ids, trigger)
        runs = tuple(self._run_subscription(invocation_id, item, trigger)
                     for item in subscription_ids)
        return self._finish_invocation(invocation_id, runs)
```

`_run_subscription` executes this fixed sequence:

1. Load an enabled source/subscription and validate a current `SourcePolicy`.
2. Validate connector configuration and commit a running `ScanRun` in a short unit of work.
3. Call the connector with no database session open.
4. Sanitize each item before analysis or persistence.
5. In one new unit of work per item, get/create source identity; append a snapshot only when the
   original content hash is new; append an observation every time; call `analyze_posting` only for a
   new snapshot; create a lead plus `JobLeadSourceLink` only when no link exists; otherwise copy only
   analysis-derived fields onto the existing lead while preserving its ID, status,
   application/follow-up dates, and user notes; add four findings with typed inputs, redacted audit
   rows, and outbox rows; advance only the link's `current_snapshot_id`; then commit.
6. Commit final run counts/status in a fresh unit of work. A connector exception records a failed
   run and invocation without creating posting state.

The analysis key is:

```python
input_manifest = {
    "snapshot": {"id": snapshot.id, "hash": snapshot.stored_content_hash},
    "producer": {"key": draft.producer_key, "version": draft.producer_version},
    "schema": draft.output_schema_version,
    "config_hash": draft.config_hash,
}
analysis_key = canonical_json_hash(input_manifest)
```

`JobLead.id` remains its generated legacy identifier. CLI job-reference resolution accepts either
that ID or a unique `(source_id, external_id)` alias such as `demo-a`; it never changes persistence
identity to make a demo test convenient.

- [ ] **Step 7: Add change and per-posting rollback coverage**

Add a test-only connector implementing `SourceConnector` that changes only `demo-b` on its second
run. Assert one new snapshot, four new findings, one changed observation, two unchanged observations,
exactly three leads remain, the existing `demo-b` workflow state is preserved, and all three earlier
snapshots remain byte-for-byte unchanged. Assert the existing link now points at the second
`demo-b` snapshot. Inject a failure after snapshot
flush and assert that posting's snapshot/finding/lead/audit/outbox graph is absent while already
committed postings and the failed run record remain visible.

- [ ] **Step 8: Verify the complete service slice**

Run:

```bash
.venv/bin/pytest tests/integration/test_demo_scan.py tests/unit/test_posting_uow.py \
  tests/unit/test_posting_sanitizer.py tests/unit/test_outbox_payloads.py -v
```

Expected: all pass with no API key or network access.

- [ ] **Step 9: Commit**

```bash
git add app/domain/events.py app/services/event_rows.py app/services/demo_source.py \
  app/services/scan_sources.py \
  tests/unit/test_outbox_payloads.py tests/integration/test_demo_scan.py
git commit -m "feat(scans): persist idempotent demo scans"
```

### Task 8: Replace the CLI Shell With Typer/Rich and Preserve Flat Commands

**Files:**
- Modify: `pyproject.toml`
- Replace: `app/cli.py`
- Modify: `app/__main__.py`
- Create: `app/console/__init__.py`
- Create: `app/console/runtime.py`
- Create: `app/console/schemas.py`
- Create: `app/console/output.py`
- Create: `app/console/legacy_commands.py`
- Test: `tests/unit/test_console_output.py`
- Test: `tests/integration/test_console_shell.py`
- Modify: `tests/integration/test_cli.py`

**Interfaces:**
- Consumes: existing import, rescore, packet, tracker, status, and follow-up services.
- Produces: `app: typer.Typer`, `main(argv: list[str] | None = None) -> int`, `ConsoleContext`,
  `OutputFormat`, and `emit(...)`. No argparse parser remains.

- [ ] **Step 1: Write failing shell/output compatibility tests**

```python
def test_help_lists_new_groups_and_flat_aliases(runner):
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in ("scan", "jobs", "review", "demo", "ingest", "score", "packet",
                 "list", "status", "followups", "export"):
        assert name in result.stdout


def test_json_envelope_is_stable_and_has_no_ansi(capsys):
    emit("test.command", {"b": 2, "a": 1}, OutputFormat.JSON, no_color=True)
    raw = capsys.readouterr().out
    assert "\x1b[" not in raw
    assert json.loads(raw) == {
        "schema_version": "1", "command": "test.command", "data": {"a": 1, "b": 2}
    }


def test_programmatic_main_keeps_legacy_return_contract(tmp_path, monkeypatch):
    configure_test_environment(tmp_path, monkeypatch)
    assert main(["followups", "--due"]) == 0
    assert main(["packet", "--job-id", "missing"]) == 1
```

- [ ] **Step 2: Run tests and verify Typer shell is absent**

Run:

```bash
.venv/bin/pytest tests/unit/test_console_output.py tests/integration/test_console_shell.py \
  tests/integration/test_cli.py -v
```

Expected: new tests fail because `app` and console modules do not exist; existing CLI tests still pass.

- [ ] **Step 3: Add and install terminal runtime dependencies**

Add `"rich>=14.1,<15"` and `"typer>=0.20,<1"` to the existing `[project].dependencies` array, then
add the exact entry point:

```toml
[project.scripts]
huntress = "app.cli:app"
```

Run: `.venv/bin/pip install -e ".[dev]"`

Expected: the editable install succeeds and Typer/Rich imports work. The entry point is added in the
same task that defines `app`, so no intermediate commit exposes a broken `huntress` executable.

- [ ] **Step 4: Define output schemas and stream-safe rendering**

```python
class OutputFormat(str, Enum):
    HUMAN = "human"
    JSON = "json"
    JSONL = "jsonl"


class OutputEnvelope(BaseModel):
    schema_version: Literal["1"] = "1"
    command: str
    data: JsonValue


def emit(command: str, data: JsonValue, output_format: OutputFormat, *, no_color: bool) -> None:
    if output_format is OutputFormat.JSON:
        typer.echo(OutputEnvelope(command=command, data=data).model_dump_json())
        return
    if output_format is OutputFormat.JSONL:
        rows = data if isinstance(data, list) else [data]
        for row in rows:
            typer.echo(OutputEnvelope(command=command, data=row).model_dump_json())
        return
    Console(file=sys.stdout, no_color=no_color).print(Pretty(data))
```

Instantiate Rich consoles during invocation, never at module import. Error helpers bind a separate
`Console(file=sys.stderr)`; machine output contains no migration hints or Rich markup.

- [ ] **Step 5: Build a lazy per-invocation composition context**

```python
@dataclass
class ConsoleContext:
    settings: Settings

    @cached_property
    def engine(self) -> Engine:
        engine = create_engine_for(self.settings)
        init_db(engine)
        return engine

    @cached_property
    def uow_factory(self) -> UnitOfWorkFactory:
        return make_uow_factory(self.engine)

    @cached_property
    def registry(self) -> ConnectorRegistry:
        registry = ConnectorRegistry()
        registry.register(DemoConnector())
        return registry

    @cached_property
    def scan_service(self) -> ScanService:
        return ScanService(self.uow_factory, self.registry, load_rules(), load_variants())
```

The root callback sets `ctx.obj = ConsoleContext(Settings())`; `--help` must not touch the database.

- [ ] **Step 6: Register one Typer application and `main` wrapper**

```python
app = typer.Typer(name="huntress", no_args_is_help=True, rich_markup_mode="rich")


def main(argv: list[str] | None = None) -> int:
    try:
        result = app(args=argv, prog_name="huntress", standalone_mode=False)
        return int(result or 0)
    except click.exceptions.Exit as exc:
        return exc.exit_code
    except click.ClickException as exc:
        exc.show(file=sys.stderr)
        return exc.exit_code
    except click.Abort:
        return 130
```

`app/__main__.py` remains `sys.exit(main())`; the installed `huntress` entry point invokes `app`
directly as configured in Task 1.

- [ ] **Step 7: Re-register all seven flat commands as Typer aliases**

Move the bodies of current argparse branches into typed callbacks in `legacy_commands.py` and
register them on the root app. Keep these option names and behaviors exactly:

```text
ingest --file PATH | --url URL | --stdin
score --job-id ID
packet --job-id ID [--cover-letter]
list [--status STATUS] [--grade A|B|C|D]
status --job-id ID --set STATUS
followups [--due]
export --job-id ID
```

Each callback calls the same existing service/repository function, writes domain errors to stderr,
and raises `typer.Exit(code=1)` on failure. Keep `main([...])` returning the old integer codes. Do not
retain a second argparse parser.

- [ ] **Step 8: Verify shell, streams, and every legacy command**

Run:

```bash
.venv/bin/pytest tests/unit/test_console_output.py tests/integration/test_console_shell.py \
  tests/integration/test_cli.py -v
```

Expected: all pass; `python -m app`, `huntress`, and `main([...])` share the same callbacks.

- [ ] **Step 9: Commit**

```bash
git add app/cli.py app/__main__.py app/console tests/unit/test_console_output.py \
  tests/integration/test_console_shell.py tests/integration/test_cli.py pyproject.toml
git commit -m "feat(cli): add Typer and Rich console shell"
```

### Task 9: Expose Demo Scan, Job Query, Status, and Reset Commands

**Files:**
- Create: `app/services/job_query_service.py`
- Create: `app/services/job_workflow_service.py`
- Create: `app/services/demo_reset.py`
- Create: `app/console/scan_commands.py`
- Create: `app/console/job_commands.py`
- Create: `app/console/demo_commands.py`
- Modify: `app/cli.py`
- Modify: `app/console/legacy_commands.py`
- Test: `tests/unit/test_job_workflow_service.py`
- Test: `tests/integration/test_console_demo.py`
- Test: `tests/integration/test_console_jobs.py`

**Interfaces:**
- Consumes: `ScanService`, recruiter repositories/UoW, and `transition(JobLead, ApplicationStatus)`.
- Produces: `JobQueryService`, `JobWorkflowService`, `DemoResetService`, and nested `scan`, `jobs`,
  and `demo` Typer groups.

- [ ] **Step 1: Write failing JSON/demo/status tests**

```python
def test_scan_run_json_is_one_parseable_document(runner, cli_env):
    result = runner.invoke(app, ["scan", "run", "--source", "demo", "--format", "json"])
    assert result.exit_code == 0
    envelope = json.loads(result.stdout)
    assert envelope["command"] == "scan.run"
    assert envelope["data"]["counts"]["new"] == 3


def test_demo_reset_never_deletes_manual_leads(runner, cli_env, manual_lead):
    scan_demo(runner)
    result = runner.invoke(app, ["demo", "reset", "--yes", "--format", "json"])
    assert result.exit_code == 0
    assert load_lead(manual_lead.id) is not None
    assert count_demo_postings() == 0


def test_demo_reset_failure_rolls_back_every_delete(reset_service_factory, engine):
    reset_service = reset_service_factory(
        after_delete=lambda table: (_ for _ in ()).throw(RuntimeError(table))
        if table == "analysis_finding" else None
    )
    before = reset_service.preview()
    with pytest.raises(RuntimeError):
        reset_service.reset()
    assert reset_service.preview() == before


def test_jobs_status_and_flat_status_share_workflow(runner, cli_env, demo_a_id):
    nested = runner.invoke(app, ["jobs", "status", demo_a_id, "reviewed", "--format", "json"])
    assert nested.exit_code == 0
    assert load_lead(demo_a_id).status is ApplicationStatus.REVIEWED
```

- [ ] **Step 2: Run tests and confirm command groups are absent**

Run:

```bash
.venv/bin/pytest tests/unit/test_job_workflow_service.py tests/integration/test_console_demo.py \
  tests/integration/test_console_jobs.py -v
```

Expected: FAIL because the services and command groups do not exist.

- [ ] **Step 3: Implement stable job query models and ordering**

```python
class JobListQuery(BaseModel):
    model_config = ConfigDict(frozen=True)
    status: ApplicationStatus | None = None
    grade: Grade | None = None
    limit: int = Field(default=100, ge=1, le=1000)


class JobSummary(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    source_id: str
    source_external_id: str
    title: str | None
    company: str | None
    grade: str | None
    score: int | None
    risk: str | None
    status: str
    posted_at: date | None
    first_seen_at: datetime


class JobDetail(JobSummary):
    snapshot_id: str
    snapshot_hash: str
    source_url: str
    redacted_excerpt: str
    score_breakdown: list[dict[str, JsonValue]]
    matched_skills: list[str]
    missing_skills: list[str]
    red_flags: list[str]
    resume_variant: str | None
    finding_provenance: list[dict[str, JsonValue]]


class JobQueryService:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def list(self, query: JobListQuery) -> list[JobSummary]:
        with Session(self._engine) as session:
            statement = (
                select(JobLead, SourcePosting)
                .join(JobLeadSourceLink, JobLead.id == JobLeadSourceLink.job_lead_id)
                .join(SourcePosting, JobLeadSourceLink.source_posting_id == SourcePosting.id)
            )
            if query.status is not None:
                statement = statement.where(JobLead.status == query.status)
            if query.grade is not None:
                statement = statement.where(JobLead.fit_grade == query.grade.value)
            statement = statement.order_by(col(JobLead.fit_score).desc(), JobLead.id).limit(query.limit)
            return [JobSummary(
                id=lead.id,
                source_id=posting.source_definition_id,
                source_external_id=posting.external_id,
                title=lead.role_title,
                company=lead.company,
                grade=lead.fit_grade,
                score=lead.fit_score,
                risk=lead.risk_level,
                status=lead.status.value,
                posted_at=lead.date_posted,
                first_seen_at=posting.first_seen_at,
            ) for lead, posting in session.exec(statement).all()]

    def resolve_ref(self, job_ref: str) -> str:
        """Return a lead ID from a lead ID, `source:external`, or unique external alias."""

    def show(self, job_ref: str) -> JobDetail:
        lead_id = self.resolve_ref(job_ref)
        return self._load_detail(lead_id)

    def list_details(self, *, limit: int = 100) -> list[JobDetail]:
        summaries = self.list(JobListQuery(limit=limit))
        return [self._load_detail(item.id) for item in summaries]
```

`resolve_ref` first checks `JobLead.id`, then parses `source:external`, then permits a bare external
ID only when exactly one `SourcePosting` matches; zero raises `JobNotFound`, and multiple matches
raise `AmbiguousJobReference` with the explicit aliases the user can choose.

- [ ] **Step 4: Implement one audited status workflow**

```python
class JobWorkflowService:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Callable[[], datetime] = utc_now) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    def change_status(self, job_id: str, target: ApplicationStatus) -> StatusChangeResult:
        with self._uow_factory() as uow:
            lead = uow.postings.get_lead(job_id)
            if lead is None:
                raise JobNotFound(job_id)
            previous = lead.status
            transition(lead, target)
            uow.postings.save_lead(lead)
            uow.events.add_audit(AuditEvent(
                event_type="status_changed", job_lead_id=lead.id,
                payload={"from": previous.value, "to": target.value},
            ))
            draft = status_changed_event(
                job_id=lead.id,
                posting_id=(
                    link.source_posting_id
                    if (link := uow.postings.get_link_by_lead(lead.id)) is not None
                    else None
                ),
                previous=previous.value,
                current=target.value,
                now=self._clock(),
            )
            uow.events.add_outbox(outbox_row(draft))
            uow.commit()
        return StatusChangeResult(job_id=lead.id, previous=previous, current=target)
```

Add `get_lead`, `save_lead`, and ordered `list_leads` flush/query methods to `PostingRepository`.
Update both nested and flat status callbacks to call this service.

- [ ] **Step 5: Implement source resolution and demo reset**

`scan run --source demo` calls `ensure_demo_source`, resolves enabled demo subscriptions with
`SourceRepository.list_enabled_subscriptions`, and passes their IDs to `ScanService`. Support exactly
one selector among `--subscription ID`, `--source ID`, and `--all`; selector errors exit 2.

Define the immutable reset preview:

```python
class DemoResetPlan(BaseModel):
    model_config = ConfigDict(frozen=True)
    posting_ids: tuple[str, ...]
    snapshot_ids: tuple[str, ...]
    finding_ids: tuple[str, ...]
    finding_input_ids: tuple[str, ...]
    observation_ids: tuple[str, ...]
    run_ids: tuple[str, ...]
    invocation_ids: tuple[str, ...]
    lead_ids: tuple[str, ...]
    link_ids: tuple[str, ...]
    packet_ids: tuple[str, ...]
    audit_ids: tuple[str, ...]
    outbox_ids: tuple[str, ...]
    retained_packet_paths: tuple[str, ...]


class DemoResetResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    deleted_counts: dict[str, int]
    retained_packet_paths: tuple[str, ...]
```

`preview()` resolves those IDs from `SourceDefinition.id == "demo"` without mutation and reports
counts before the prompt.

`reset()` resolves the same graph again inside one `PostingUnitOfWork` transaction and deletes in
this exact order: `ApplicationPacketRow`; `AnalysisFindingInput`; `AnalysisFinding`;
`ScanObservation`; matching `OutboxEvent`; matching `AuditEvent`; `JobLeadSourceLink`; demo-linked
`JobLead`; `PostingSnapshot`; `SourcePosting`; `ScanRun`; and `ScanInvocation` rows whose runs are all
demo.
It keeps the demo `SourceDefinition`/`SourceSubscription` configured and never deletes files; packet
paths are reported as retained so the user can remove them manually. Non-demo/shared IDs are
excluded from the plan. A failure injected after each model delete must roll back the entire graph.
The constructor accepts an `after_delete: Callable[[str], None]` hook defaulting to a no-op solely
for deterministic failure-injection tests.
Human mode shows the preview and asks for confirmation; JSON/JSONL require `--yes` and never prompt.

- [ ] **Step 6: Register commands and stable machine output**

```text
huntress scan run [--subscription ID | --source ID | --all] [--format human|json|jsonl]
huntress jobs list [--status STATUS] [--grade GRADE] [--format human|json|jsonl]
huntress jobs show ID [--format human|json]
huntress jobs status ID STATUS [--format human|json]
huntress demo reset [--yes] [--format human|json]
```

Human scan output is a Rich summary table. JSON uses the `OutputEnvelope` and serializes the exact
`ScanInvocationResult` fields; no progress bars, hints, or ANSI escape sequences enter stdout.

- [ ] **Step 7: Verify commands, shared workflow, and safe reset**

Run:

```bash
.venv/bin/pytest tests/unit/test_job_workflow_service.py tests/integration/test_console_demo.py \
  tests/integration/test_console_jobs.py tests/integration/test_cli.py -v
```

Expected: all pass; flat aliases remain compatible and reset preserves manual rows.

- [ ] **Step 8: Commit**

```bash
git add app/services/job_query_service.py app/services/job_workflow_service.py \
  app/services/demo_reset.py app/console app/cli.py tests/unit/test_job_workflow_service.py \
  tests/integration/test_console_demo.py tests/integration/test_console_jobs.py
git commit -m "feat(cli): expose demo scan and job workflows"
```

### Task 10: Add Guided Review and the Exact Offline Smoke Gate

**Files:**
- Create: `app/services/review_queue.py`
- Create: `app/console/review_commands.py`
- Modify: `app/cli.py`
- Modify: `tests/unit/test_layer_boundaries.py`
- Create: `tests/unit/test_review_queue.py`
- Create: `tests/integration/test_console_review.py`
- Create: `tests/integration/test_recruiter_console_smoke.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: `JobQueryService`, `JobWorkflowService`, existing `generate_packet`, and output helpers.
- Produces: `ReviewAction`, `ReviewItem`, `ReviewQueueService.queue/apply`, and the root
  `huntress review` command.

- [ ] **Step 1: Write failing queue, non-interactive, and scripted-review tests**

```python
def test_review_queue_places_demo_a_first(review_service):
    items = review_service.queue()
    assert [item.grade for item in items] == ["A", "B", "D"]
    assert items[0].source_external_id == "demo-a"


def test_review_json_never_prompts(runner, cli_env, monkeypatch):
    scan_demo(runner)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("JSON review prompted"))
    result = runner.invoke(app, ["review", "--format", "json"], input=None)
    assert result.exit_code == 0
    assert len(json.loads(result.stdout)["data"]) == 3


def test_scripted_review_marks_top_lead_reviewed(runner, cli_env):
    scan_demo(runner)
    result = runner.invoke(app, ["review"], input="reviewed\nquit\n")
    assert result.exit_code == 0
    assert load_demo_lead("demo-a").status is ApplicationStatus.REVIEWED


def test_review_queue_breaks_score_ties_by_newer_posting_then_first_seen(tied_review_service):
    assert [item.source_external_id for item in tied_review_service.queue()] == [
        "newer-posted", "newer-first-seen", "older-first-seen"
    ]
```

- [ ] **Step 2: Run tests and confirm guided review is absent**

Run: `.venv/bin/pytest tests/unit/test_review_queue.py tests/integration/test_console_review.py -v`

Expected: collection fails because `app.services.review_queue` does not exist.

- [ ] **Step 3: Implement deterministic review ordering and actions**

```python
class ReviewAction(str, Enum):
    REVIEWED = "reviewed"
    SKIP = "skip"
    PACKET = "packet"
    NEXT = "next"
    QUIT = "quit"


class ReviewItem(BaseModel):
    model_config = ConfigDict(frozen=True)
    job_id: str
    source_external_id: str
    grade: str
    score: int
    risk: str
    recommendation_rank: int
    risk_rank: int
    posted_at: date | None
    first_seen_at: datetime
    detail: JobDetail

    @classmethod
    def from_detail(cls, detail: JobDetail) -> "ReviewItem":
        if detail.grade is None or detail.score is None or detail.risk is None:
            raise UnscoredJob(detail.id)
        recommendation_rank = 2 if detail.risk == "high" or detail.grade == "D" else (
            0 if detail.grade == "A" else 1
        )
        return cls(
            job_id=detail.id,
            source_external_id=detail.source_external_id,
            grade=detail.grade,
            score=detail.score,
            risk=detail.risk,
            recommendation_rank=recommendation_rank,
            risk_rank={"low": 0, "medium": 1, "high": 2}[detail.risk],
            posted_at=detail.posted_at,
            first_seen_at=detail.first_seen_at,
            detail=detail,
        )


class ReviewActionResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    action: ReviewAction
    status: StatusChangeResult | None = None
    packet_path: Path | None = None


class ReviewQueueService:
    def __init__(
        self,
        query_service: JobQueryService,
        workflow_service: JobWorkflowService,
        packet_builder: Callable[[str], Path],
    ) -> None:
        self._query = query_service
        self._workflow = workflow_service
        self._packet_builder = packet_builder

    def queue(self, limit: int = 100) -> list[ReviewItem]:
        items = [ReviewItem.from_detail(item) for item in self._query.list_details(limit=limit)]
        return sorted(items, key=lambda item: (
            item.recommendation_rank,
            item.risk_rank,
            -item.score,
            -(item.posted_at or date.min).toordinal(),
            -item.first_seen_at.timestamp(),
            item.job_id,
        ))

    def apply(self, job_id: str, action: ReviewAction) -> ReviewActionResult:
        if action is ReviewAction.REVIEWED:
            return ReviewActionResult(action=action, status=self._workflow.change_status(
                job_id, ApplicationStatus.REVIEWED))
        if action is ReviewAction.SKIP:
            return ReviewActionResult(action=action, status=self._workflow.change_status(
                job_id, ApplicationStatus.SKIP))
        if action is ReviewAction.PACKET:
            return ReviewActionResult(action=action, packet_path=self._packet_builder(job_id))
        return ReviewActionResult(action=action)
```

Recommendation rank is `apply=0`, `investigate=1`, `skip=2`; risk rank is `low=0`, `medium=1`,
`high=2`. Derive recommendation from the persisted grade/risk exactly as current packet generation
does, rather than introducing a second scoring rule.

- [ ] **Step 4: Render the interactive Rich review loop**

For each queued item, render source/snapshot provenance, role/company, score/grade, component
breakdown, matched/missing skills, red flags, resume variant, and a redacted posting excerpt. Prompt
with the exact choices `reviewed`, `skip`, `packet`, `next`, `quit`. After an action, render its
result and continue unless `quit` was selected. There is no submit or send choice.

```python
@app.command("review")
def review_command(
    ctx: typer.Context,
    output_format: OutputFormat = typer.Option(OutputFormat.HUMAN, "--format"),
    no_color: bool = typer.Option(False, "--no-color"),
) -> None:
    service = build_review_service(ctx.obj)
    if output_format is not OutputFormat.HUMAN:
        emit("review.queue", [item.model_dump(mode="json") for item in service.queue()],
             output_format, no_color=no_color)
        return
    for item in service.queue():
        render_review_item(item, no_color=no_color)
        action = typer.prompt("Action", type=click.Choice([item.value for item in ReviewAction]))
        result = service.apply(item.job_id, ReviewAction(action))
        if result.action is ReviewAction.QUIT:
            break
```

- [ ] **Step 5: Add the exact cross-process-style smoke test**

```python
def test_complete_offline_recruiter_walkthrough(runner, cli_env, no_network):
    assert runner.invoke(app, ["demo", "reset", "--yes"]).exit_code == 0
    first = runner.invoke(app, ["scan", "run", "--source", "demo", "--format", "json"])
    assert json.loads(first.stdout)["data"]["counts"]["new"] == 3

    queue = runner.invoke(app, ["review", "--format", "json"])
    assert [row["grade"] for row in json.loads(queue.stdout)["data"]] == ["A", "B", "D"]

    reviewed = runner.invoke(app, ["review"], input="reviewed\nquit\n")
    assert reviewed.exit_code == 0

    second = runner.invoke(app, ["scan", "run", "--source", "demo", "--format", "json"])
    assert json.loads(second.stdout)["data"]["counts"]["unchanged"] == 3

    fresh = build_runner_with_same_database(cli_env)
    shown = fresh.invoke(app, ["jobs", "show", "demo-a", "--format", "json"])
    assert json.loads(shown.stdout)["data"]["status"] == "reviewed"
```

The `no_network` fixture replaces socket connection functions with an assertion failure and removes
both LLM API-key environment variables.

- [ ] **Step 6: Strengthen layer-boundary tests**

Add `app.sources`, `app.console`, `typer`, `rich`, `sqlmodel`, and `sqlalchemy` to the imports
forbidden from `app/parsing` and `app/scoring`. Keep path anchoring and the non-vacuous module check.

- [ ] **Step 7: Document the manual walkthrough**

Add this tested block to `README.md`:

```bash
huntress demo reset
huntress scan run --source demo --format json
huntress review
huntress jobs list
huntress jobs show demo-a
```

Explain that reset affects demo-owned records only, the first scan yields A/B/D examples, rerunning
is idempotent, review can change status or draft a packet, and no command applies or sends anything.

- [ ] **Step 8: Run focused and full verification**

Run:

```bash
.venv/bin/pytest tests/integration/test_recruiter_console_smoke.py -v
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/mypy --strict app/
verification_db_dir="$(mktemp -d /tmp/job-huntress-verify.XXXXXX)"
verification_db_url="sqlite:///$verification_db_dir/verify.db"
ALEMBIC_DATABASE_URL="$verification_db_url" .venv/bin/alembic upgrade head
ALEMBIC_DATABASE_URL="$verification_db_url" .venv/bin/alembic check
```

Expected: the smoke passes, all existing and new tests pass, Ruff/mypy are clean, and Alembic reports
no model/schema drift.

- [ ] **Step 9: Commit**

```bash
git add app/services/review_queue.py app/console/review_commands.py app/cli.py README.md \
  tests/unit/test_review_queue.py tests/unit/test_layer_boundaries.py \
  tests/integration/test_console_review.py tests/integration/test_recruiter_console_smoke.py
git commit -m "feat(cli): add guided recruiter demo workflow"
```

---

## Slice Completion Gate

This plan is complete only when a fresh local install can run the five-command README walkthrough,
the second demo scan proves snapshot/finding idempotency, and a fresh process observes the reviewed
status. Production connectors, scheduling, source-catalog discovery, candidate documents, ATS-style
resume analysis, application artifacts, FTS/vector indexes, webhooks, and external skill packages
each remain separate implementation plans built on the contracts delivered here.
