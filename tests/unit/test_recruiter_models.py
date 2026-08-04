from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from app.config.settings import Settings
from app.security.persisted_value_policy import UnsafePersistedValue
from app.tracker.db import create_engine_for, init_db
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


def test_recruiter_schema_is_at_head(settings: Settings) -> None:
    engine = create_engine_for(settings)
    init_db(engine)

    assert set(inspect(engine).get_table_names()) >= RECRUITER_TABLES


def test_recruiter_ids_are_full_uuids_and_timestamps_are_utc() -> None:
    generated = new_uuid()
    timestamp = utc_now()

    assert str(UUID(generated)) == generated
    assert timestamp.tzinfo is UTC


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
    from app.tracker.migrations import upgrade_database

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
