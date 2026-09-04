from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import JSON, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

import app.tracker.recruiter_models as recruiter_models
from app.config.settings import Settings
from app.security.persisted_value_policy import UnsafePersistedValue
from app.tracker.db import create_engine_for, init_db
from app.tracker.migrations import upgrade_database
from app.tracker.models import ApplicationPacketRow, JobLead
from app.tracker.recruiter_models import (
    AnalysisFinding,
    JobLeadSourceLink,
    PostingSnapshot,
    ScanInvocation,
    ScanRun,
    SourceDefinition,
    SourcePosting,
    SourceSubscription,
    new_uuid,
    utc_now,
)

RECRUITER_TABLES = {
    "source_definition",
    "source_subscription",
    "scan_invocation",
    "scan_run",
    "source_posting",
    "posting_snapshot",
    "job_lead_source_link",
    "scan_observation",
    "analysis_finding",
    "analysis_finding_input",
    "outbox_event",
}
LEGACY_SCHEMA_TABLES = {
    "alembic_version",
    "applicationpacketrow",
    "auditevent",
    "joblead",
    "schemaversion",
}

RECRUITER_COLUMNS = {
    "source_definition": {
        "id",
        "adapter_kind",
        "adapter_version",
        "config_schema_version",
        "display_name",
        "credibility_tier",
        "access_method",
        "source_url",
        "policy_terms_url",
        "enabled",
        "config_json",
        "retained_fields",
        "policy_reviewed_at",
        "policy_review_expires_at",
        "created_at",
    },
    "source_subscription": {
        "id",
        "source_definition_id",
        "name",
        "query_json",
        "enabled",
        "created_at",
    },
    "scan_invocation": {
        "id",
        "trigger",
        "status",
        "started_at",
        "finished_at",
        "counts",
        "error_summary",
    },
    "scan_run": {
        "id",
        "invocation_id",
        "subscription_id",
        "status",
        "adapter_version",
        "config_schema_version",
        "started_at",
        "finished_at",
        "counts",
        "response_metadata",
        "error_summary",
    },
    "source_posting": {
        "id",
        "source_definition_id",
        "external_id",
        "canonical_url",
        "direct_url",
        "availability",
        "first_seen_at",
        "last_seen_at",
    },
    "posting_snapshot": {
        "id",
        "source_posting_id",
        "redacted_text",
        "normalized_text",
        "title",
        "company",
        "sanitized_payload",
        "original_content_hash",
        "stored_content_hash",
        "fetched_at",
        "created_at",
    },
    "job_lead_source_link": {
        "job_lead_id",
        "source_posting_id",
        "current_snapshot_id",
        "created_at",
        "updated_at",
    },
    "scan_observation": {
        "id",
        "scan_run_id",
        "source_posting_id",
        "posting_snapshot_id",
        "external_id",
        "outcome",
        "observed_at",
        "safe_error_code",
        "error_summary",
    },
    "analysis_finding": {
        "id",
        "analysis_key",
        "posting_snapshot_id",
        "job_lead_id",
        "kind",
        "producer_key",
        "producer_version",
        "output_schema_version",
        "config_hash",
        "deterministic",
        "input_manifest",
        "payload",
        "created_at",
    },
    "analysis_finding_input": {
        "id",
        "analysis_finding_id",
        "position",
        "subject_type",
        "subject_id",
        "content_hash",
    },
    "outbox_event": {
        "id",
        "schema_version",
        "event_type",
        "aggregate_type",
        "aggregate_id",
        "aggregate_hash",
        "allowlist_class",
        "payload",
        "state",
        "attempts",
        "created_at",
        "delivered_at",
    },
}


def source_definition(**overrides: Any) -> SourceDefinition:
    values: dict[str, Any] = {
        "id": "demo",
        "adapter_kind": "demo",
        "adapter_version": "1.0.0",
        "config_schema_version": "1",
        "display_name": "Demo source",
        "credibility_tier": "first_party",
        "access_method": "demo",
    }
    values.update(overrides)
    return SourceDefinition(**values)


def source_subscription(**overrides: Any) -> SourceSubscription:
    values: dict[str, Any] = {
        "id": "demo-subscription",
        "source_definition_id": "demo",
        "name": "Demo subscription",
    }
    values.update(overrides)
    return SourceSubscription(**values)


def scan_run(**overrides: Any) -> ScanRun:
    values: dict[str, Any] = {
        "invocation_id": "invocation",
        "subscription_id": "demo-subscription",
        "adapter_version": "1.0.0",
        "config_schema_version": "1",
    }
    values.update(overrides)
    return ScanRun(**values)


def seed_posting(session: Session) -> SourcePosting:
    source = source_definition()
    posting = SourcePosting(
        source_definition_id=source.id,
        external_id="posting-1",
        canonical_url="https://jobs.example/posting-1",
    )
    session.add_all([source, posting])
    session.commit()
    return posting


def snapshot(posting_id: str) -> PostingSnapshot:
    return PostingSnapshot(
        source_posting_id=posting_id,
        redacted_text="redacted",
        normalized_text="normalized",
        original_content_hash="same-original-hash",
        stored_content_hash="same-stored-hash",
        fetched_at=datetime(2026, 8, 4, tzinfo=UTC),
    )


def finding() -> AnalysisFinding:
    return AnalysisFinding(
        analysis_key="same-analysis-key",
        producer_key="prescreen",
        producer_version="1.0.0",
        output_schema_version="1",
        input_manifest={"posting": "hash"},
        payload={"grade": "A"},
    )


def test_recruiter_migration_defines_exact_table_set(settings: Settings) -> None:
    engine = create_engine_for(settings)
    upgrade_database(engine)

    module_table_names = {
        value.__tablename__
        for value in vars(recruiter_models).values()
        if isinstance(value, type)
        and value.__module__ == recruiter_models.__name__
        and getattr(value, "__tablename__", None) is not None
    }
    assert module_table_names == RECRUITER_TABLES
    assert set(inspect(engine).get_table_names()) == (
        RECRUITER_TABLES | LEGACY_SCHEMA_TABLES | {"email_scan_state"}
    )


def test_recruiter_schema_has_required_columns_and_constraints(settings: Settings) -> None:
    engine = create_engine_for(settings)
    upgrade_database(engine)
    schema = inspect(engine)

    assert {
        table_name: {column["name"] for column in schema.get_columns(table_name)}
        for table_name in RECRUITER_TABLES
    } == RECRUITER_COLUMNS

    scan_run_columns = {column["name"]: column for column in schema.get_columns("scan_run")}
    assert isinstance(scan_run_columns["response_metadata"]["type"], JSON)

    def unique_column_sets(table_name: str) -> set[tuple[str, ...]]:
        constraints = {
            tuple(constraint["column_names"])
            for constraint in schema.get_unique_constraints(table_name)
        }
        indexes = {
            tuple(index["column_names"])
            for index in schema.get_indexes(table_name)
            if index["unique"]
        }
        return constraints | indexes

    assert {table_name: unique_column_sets(table_name) for table_name in RECRUITER_TABLES} == {
        "analysis_finding": {("analysis_key",)},
        "analysis_finding_input": {("analysis_finding_id", "position")},
        "job_lead_source_link": {("source_posting_id",)},
        "outbox_event": set(),
        "posting_snapshot": {("source_posting_id", "original_content_hash")},
        "scan_invocation": set(),
        "scan_observation": {("scan_run_id", "source_posting_id")},
        "scan_run": set(),
        "source_definition": set(),
        "source_posting": {("source_definition_id", "external_id")},
        "source_subscription": set(),
    }

    assert {
        table_name: tuple(schema.get_pk_constraint(table_name)["constrained_columns"])
        for table_name in RECRUITER_TABLES
    } == {
        table_name: ("job_lead_id",) if table_name == "job_lead_source_link" else ("id",)
        for table_name in RECRUITER_TABLES
    }

    def foreign_key_specs(table_name: str) -> set[tuple[tuple[str, ...], str, tuple[str, ...]]]:
        return {
            (
                tuple(foreign_key["constrained_columns"]),
                foreign_key["referred_table"],
                tuple(foreign_key["referred_columns"]),
            )
            for foreign_key in schema.get_foreign_keys(table_name)
        }

    assert {table_name: foreign_key_specs(table_name) for table_name in RECRUITER_TABLES} == {
        "analysis_finding": {
            (("job_lead_id",), "joblead", ("id",)),
            (("posting_snapshot_id",), "posting_snapshot", ("id",)),
        },
        "analysis_finding_input": {
            (("analysis_finding_id",), "analysis_finding", ("id",)),
        },
        "job_lead_source_link": {
            (("current_snapshot_id",), "posting_snapshot", ("id",)),
            (("job_lead_id",), "joblead", ("id",)),
            (("source_posting_id",), "source_posting", ("id",)),
        },
        "outbox_event": set(),
        "posting_snapshot": {
            (("source_posting_id",), "source_posting", ("id",)),
        },
        "scan_invocation": set(),
        "scan_observation": {
            (("posting_snapshot_id",), "posting_snapshot", ("id",)),
            (("scan_run_id",), "scan_run", ("id",)),
            (("source_posting_id",), "source_posting", ("id",)),
        },
        "scan_run": {
            (("invocation_id",), "scan_invocation", ("id",)),
            (("subscription_id",), "source_subscription", ("id",)),
        },
        "source_definition": set(),
        "source_posting": {
            (("source_definition_id",), "source_definition", ("id",)),
        },
        "source_subscription": {
            (("source_definition_id",), "source_definition", ("id",)),
        },
    }

    def index_specs(table_name: str) -> set[tuple[tuple[str, ...], bool]]:
        return {
            (tuple(index["column_names"]), bool(index["unique"]))
            for index in schema.get_indexes(table_name)
        }

    assert {table_name: index_specs(table_name) for table_name in RECRUITER_TABLES} == {
        "analysis_finding": {
            (("analysis_key",), True),
            (("job_lead_id",), False),
            (("posting_snapshot_id",), False),
        },
        "analysis_finding_input": {(("analysis_finding_id",), False)},
        "job_lead_source_link": {
            (("current_snapshot_id",), False),
            (("source_posting_id",), True),
        },
        "outbox_event": set(),
        "posting_snapshot": {(("source_posting_id",), False)},
        "scan_invocation": set(),
        "scan_observation": {
            (("scan_run_id",), False),
            (("source_posting_id",), False),
        },
        "scan_run": {
            (("invocation_id",), False),
            (("subscription_id",), False),
        },
        "source_definition": set(),
        "source_posting": {(("source_definition_id",), False)},
        "source_subscription": {(("source_definition_id",), False)},
    }


def test_recruiter_ids_are_full_uuids_and_timestamps_are_utc() -> None:
    generated = new_uuid()
    timestamp = utc_now()

    assert str(UUID(generated)) == generated
    assert timestamp.tzinfo is UTC


def test_snapshot_metadata_migration_preserves_existing_evidence(settings: Settings) -> None:
    engine = create_engine_for(settings)
    upgrade_database(engine, "0003_email_scan_state")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO source_definition "
            "(id, adapter_kind, adapter_version, config_schema_version, display_name, "
            "credibility_tier, access_method, enabled, config_json, retained_fields, created_at) "
            "VALUES ('source', 'demo', '1', '1', 'Source', 'official_board', 'demo', 1, "
            "'{}', '[]', '2026-08-20 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO source_posting "
            "(id, source_definition_id, external_id, canonical_url, availability, "
            "first_seen_at, last_seen_at) VALUES "
            "('posting', 'source', 'job-1', 'https://example.test/jobs/1', 'open', "
            "'2026-08-20 00:00:00', '2026-08-20 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO posting_snapshot "
            "(id, source_posting_id, redacted_text, normalized_text, sanitized_payload, "
            "original_content_hash, stored_content_hash, fetched_at, created_at) VALUES "
            "('snapshot', 'posting', 'evidence', 'evidence', '{}', 'original', 'stored', "
            "'2026-08-20 00:00:00', '2026-08-20 00:00:00')"
        ))

    upgrade_database(engine)

    with engine.connect() as connection:
        row = connection.execute(text(
            "SELECT redacted_text, title, company FROM posting_snapshot WHERE id = 'snapshot'"
        )).one()
    assert row == ("evidence", None, None)


def test_snapshot_identity_is_unique(settings: Settings) -> None:
    engine = create_engine_for(settings)
    init_db(engine)
    with Session(engine) as session:
        posting = seed_posting(session)
        session.add_all([snapshot(posting.id), snapshot(posting.id)])

        with pytest.raises(IntegrityError):
            session.commit()


def test_analysis_key_is_unique(settings: Settings) -> None:
    engine = create_engine_for(settings)
    init_db(engine)
    with Session(engine) as session:
        session.add_all([finding(), finding()])

        with pytest.raises(IntegrityError):
            session.commit()


def test_job_lead_source_link_is_one_to_one(settings: Settings) -> None:
    engine = create_engine_for(settings)
    init_db(engine)
    with Session(engine) as session:
        posting = seed_posting(session)
        stored_snapshot = snapshot(posting.id)
        first_lead = JobLead(
            source="demo",
            description_raw="first",
            description_clean="first",
        )
        second_lead = JobLead(
            source="demo",
            description_raw="second",
            description_clean="second",
        )
        session.add_all([stored_snapshot, first_lead, second_lead])
        session.commit()
        session.add_all(
            [
                JobLeadSourceLink(
                    job_lead_id=first_lead.id,
                    source_posting_id=posting.id,
                    current_snapshot_id=stored_snapshot.id,
                ),
                JobLeadSourceLink(
                    job_lead_id=second_lead.id,
                    source_posting_id=posting.id,
                    current_snapshot_id=stored_snapshot.id,
                ),
            ]
        )

        with pytest.raises(IntegrityError):
            session.commit()


UnsafeModelFactory = Callable[[dict[str, object]], object]
PersistedJsonModel = SourceDefinition | SourceSubscription | ScanRun
PersistedModelFactory = Callable[[], PersistedJsonModel]
PersistedModelType = type[SourceDefinition] | type[SourceSubscription] | type[ScanRun]


@pytest.mark.parametrize(
    "factory",
    [
        lambda value: source_definition(config_json=value),
        lambda value: source_subscription(query_json=value),
        lambda value: scan_run(response_metadata=value),
    ],
)
@pytest.mark.parametrize(
    "unsafe_value",
    [
        {"nested": {"Authorization": "Bearer actual-secret"}},
        {"endpoint": "https://user:password@example.com/job"},
        {"body": "x" * (2 * 1024 * 1024)},
    ],
)
def test_persisted_json_fields_reject_unsafe_values_during_construction(
    factory: UnsafeModelFactory,
    unsafe_value: dict[str, object],
) -> None:
    with pytest.raises(UnsafePersistedValue):
        factory(unsafe_value)


@pytest.mark.parametrize(
    ("factory", "field_name"),
    [
        (
            lambda: source_definition(id="assignment-source", config_json={"safe": True}),
            "config_json",
        ),
        (
            lambda: source_subscription(id="assignment-subscription", query_json={"safe": True}),
            "query_json",
        ),
        (
            lambda: scan_run(id="assignment-run", response_metadata={"safe": True}),
            "response_metadata",
        ),
    ],
    ids=["source-definition", "source-subscription", "scan-run"],
)
def test_persisted_json_fields_reject_unsafe_assignment(
    factory: PersistedModelFactory,
    field_name: str,
) -> None:
    model = factory()

    with pytest.raises(UnsafePersistedValue):
        setattr(model, field_name, {"nested": {"Authorization": "Bearer actual-secret"}})


@pytest.mark.parametrize(
    ("factory", "field_name"),
    [
        (
            lambda: source_definition(id="mutated-source", config_json={"safe": True}),
            "config_json",
        ),
        (
            lambda: source_subscription(
                id="mutated-subscription",
                source_definition_id="parent-source",
                query_json={"safe": True},
            ),
            "query_json",
        ),
        (
            lambda: scan_run(
                id="mutated-run",
                invocation_id="parent-invocation",
                subscription_id="parent-subscription",
                response_metadata={"safe": True},
            ),
            "response_metadata",
        ),
    ],
    ids=["source-definition", "source-subscription", "scan-run"],
)
def test_in_place_persisted_json_mutation_is_rejected_before_flush(
    settings: Settings,
    factory: PersistedModelFactory,
    field_name: str,
) -> None:
    engine = create_engine_for(settings)
    init_db(engine)
    model = factory()
    model_id = model.id

    with Session(engine) as session:
        if isinstance(model, SourceSubscription):
            session.add(source_definition(id="parent-source"))
            session.commit()
        elif isinstance(model, ScanRun):
            session.add(source_definition(id="parent-source"))
            session.commit()
            session.add_all(
                [
                    source_subscription(
                        id="parent-subscription",
                        source_definition_id="parent-source",
                    ),
                    ScanInvocation(id="parent-invocation", trigger="manual"),
                ]
            )
            session.commit()

        session.add(model)
        persisted_json = getattr(model, field_name)
        persisted_json["nested"] = {"Authorization": "Bearer actual-secret"}

        with pytest.raises(UnsafePersistedValue):
            session.flush()
        session.rollback()

    with Session(engine) as session:
        assert session.get(type(model), model_id) is None


@pytest.mark.parametrize(
    ("model_type", "model_id", "field_name"),
    [
        (SourceDefinition, "loaded-source", "config_json"),
        (SourceSubscription, "loaded-subscription", "query_json"),
        (ScanRun, "loaded-run", "response_metadata"),
    ],
    ids=["source-definition", "source-subscription", "scan-run"],
)
@pytest.mark.parametrize("operation", ["flush", "commit"])
def test_loaded_in_place_persisted_json_mutation_is_rejected(
    settings: Settings,
    model_type: PersistedModelType,
    model_id: str,
    field_name: str,
    operation: str,
) -> None:
    engine = create_engine_for(settings)
    init_db(engine)
    with Session(engine) as session:
        session.add(source_definition(id="loaded-source", config_json={"safe": True}))
        session.commit()
        session.add_all(
            [
                source_subscription(
                    id="loaded-subscription",
                    source_definition_id="loaded-source",
                    query_json={"safe": True},
                ),
                ScanInvocation(id="loaded-invocation", trigger="manual"),
            ]
        )
        session.commit()
        session.add(
            scan_run(
                id="loaded-run",
                invocation_id="loaded-invocation",
                subscription_id="loaded-subscription",
                response_metadata={"safe": True},
            )
        )
        session.commit()

    with Session(engine) as session:
        loaded = session.get(model_type, model_id)
        assert loaded is not None
        guarded_json = getattr(loaded, field_name)
        guarded_json["nested"] = {"Authorization": "Bearer actual-secret"}

        with pytest.raises(UnsafePersistedValue):
            getattr(session, operation)()
        session.rollback()

    with Session(engine) as session:
        stored = session.get(model_type, model_id)
        assert stored is not None
        assert getattr(stored, field_name) == {"safe": True}


@pytest.mark.parametrize(
    ("model_type", "model_id", "field_name"),
    [
        (SourceDefinition, "deep-source", "config_json"),
        (SourceSubscription, "deep-subscription", "query_json"),
        (ScanRun, "deep-run", "response_metadata"),
    ],
    ids=["source-definition", "source-subscription", "scan-run"],
)
@pytest.mark.parametrize(
    ("safe_json", "nested_container"),
    [
        ({"nested": {"safe": True}}, "dict"),
        ({"nested": [{"safe": True}]}, "list"),
    ],
    ids=["nested-dict", "dict-inside-list"],
)
@pytest.mark.parametrize("operation", ["flush", "commit"])
def test_loaded_deep_persisted_json_mutation_is_rejected(
    settings: Settings,
    model_type: PersistedModelType,
    model_id: str,
    field_name: str,
    safe_json: dict[str, object],
    nested_container: str,
    operation: str,
) -> None:
    engine = create_engine_for(settings)
    init_db(engine)
    with Session(engine) as session:
        session.add(source_definition(id="deep-source", config_json=safe_json))
        session.commit()
        session.add_all(
            [
                source_subscription(
                    id="deep-subscription",
                    source_definition_id="deep-source",
                    query_json=safe_json,
                ),
                ScanInvocation(id="deep-invocation", trigger="manual"),
            ]
        )
        session.commit()
        session.add(
            scan_run(
                id="deep-run",
                invocation_id="deep-invocation",
                subscription_id="deep-subscription",
                response_metadata=safe_json,
            )
        )
        session.commit()

    with Session(engine) as session:
        loaded = session.get(model_type, model_id)
        assert loaded is not None
        guarded_json = getattr(loaded, field_name)
        nested_json = guarded_json["nested"]
        if nested_container == "list":
            assert isinstance(nested_json, list)
            nested_json = nested_json[0]
        assert isinstance(nested_json, dict)
        nested_json["Authorization"] = "Bearer actual-secret"

        with pytest.raises(UnsafePersistedValue):
            getattr(session, operation)()
        session.rollback()

    with Session(engine) as session:
        stored = session.get(model_type, model_id)
        assert stored is not None
        assert getattr(stored, field_name) == safe_json


def test_validated_json_fields_round_trip_unchanged(settings: Settings) -> None:
    engine = create_engine_for(settings)
    init_db(engine)
    source = source_definition(
        config_json={
            "env_refs": {"api_key": "ADZUNA_API_KEY"},
            "endpoint": "https://api.example.com/jobs?country=us",
        }
    )
    subscription = source_subscription(query_json={"role": "QA", "remote": True})
    invocation = ScanInvocation(id="invocation", trigger="manual")
    run = scan_run(response_metadata={"request_id": "safe-id", "page": 1})
    source_id = source.id
    subscription_id = subscription.id
    run_id = run.id
    expected_config = source.config_json
    expected_query = subscription.query_json
    expected_metadata = run.response_metadata

    with Session(engine) as session:
        session.add(source)
        session.commit()
        session.add_all([subscription, invocation])
        session.commit()
        session.add(run)
        session.commit()

    with Session(engine) as session:
        stored_source = session.get(SourceDefinition, source_id)
        stored_subscription = session.get(SourceSubscription, subscription_id)
        stored_run = session.get(ScanRun, run_id)

        assert stored_source is not None
        assert stored_source.config_json == expected_config
        assert stored_subscription is not None
        assert stored_subscription.query_json == expected_query
        assert stored_run is not None
        assert stored_run.response_metadata == expected_metadata


def test_upgrade_and_downgrade_preserve_legacy_rows(settings: Settings) -> None:
    engine = create_engine_for(settings)

    upgrade_database(engine, "0001_legacy_baseline")
    lead = JobLead(
        id="legacy-lead",
        source="manual",
        role_title="AI QA Engineer",
        company="Legacy Co",
        description_raw="legacy raw",
        description_clean="legacy clean",
        red_flags=["legacy-flag"],
        score_breakdown=[{"name": "work_type", "awarded": 20}],
    )
    packet = ApplicationPacketRow(
        id="legacy-packet",
        job_lead_id=lead.id,
        resume_variant="qa",
        tailored_summary="legacy summary",
        recruiter_message="legacy message",
        application_notes="legacy notes",
    )
    lead_id = lead.id
    packet_id = packet.id
    with Session(engine) as session:
        session.add(lead)
        session.commit()
        session.add(packet)
        session.commit()

    upgrade_database(engine)
    assert set(inspect(engine).get_table_names()) >= RECRUITER_TABLES

    config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0001_legacy_baseline")
        connection.commit()

    assert set(inspect(engine).get_table_names()).isdisjoint(RECRUITER_TABLES)
    with Session(engine) as session:
        stored_lead = session.get(JobLead, lead_id)
        stored_packet = session.get(ApplicationPacketRow, packet_id)

        assert stored_lead is not None
        assert stored_lead.source == "manual"
        assert stored_lead.role_title == "AI QA Engineer"
        assert stored_lead.company == "Legacy Co"
        assert stored_lead.description_raw == "legacy raw"
        assert stored_lead.description_clean == "legacy clean"
        assert stored_lead.red_flags == ["legacy-flag"]
        assert stored_lead.score_breakdown == [{"name": "work_type", "awarded": 20}]
        assert stored_packet is not None
        assert stored_packet.job_lead_id == lead_id
        assert stored_packet.resume_variant == "qa"
        assert stored_packet.tailored_summary == "legacy summary"
        assert stored_packet.recruiter_message == "legacy message"
        assert stored_packet.application_notes == "legacy notes"
