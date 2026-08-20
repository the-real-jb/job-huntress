from datetime import UTC, date, datetime
from hashlib import sha256

import pytest
from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine, select

from app.documents.resume_variant_selector import load_variants
from app.domain.enums import ApplicationStatus
from app.scoring.scoring_rules import load_rules
from app.security.posting_sanitizer import QuarantinedPosting, sanitize_posting
from app.sources.contracts import SourceCapabilities
from app.sources.demo import DemoConnector, _load_demo_item
from app.sources.registry import ConnectorRegistry, SafeScanPage
from app.tracker.models import AuditEvent, JobLead
from app.tracker.recruiter_models import (
    AnalysisFinding,
    AnalysisFindingInput,
    JobLeadSourceLink,
    OutboxEvent,
    PostingSnapshot,
    ScanInvocation,
    ScanObservation,
    ScanRun,
    SourceDefinition,
    SourcePosting,
    SourceSubscription,
)
from app.tracker.uow import make_uow_factory


@pytest.fixture
def engine():
    engine = create_engine("sqlite://")
    event.listen(
        engine,
        "connect",
        lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"),
    )
    SQLModel.metadata.create_all(engine)
    return engine


@pytest.fixture
def scan_service(engine):
    from app.services.demo_source import ensure_demo_source
    from app.services.scan_sources import ScanService

    now = datetime(2026, 8, 16, tzinfo=UTC)
    factory = make_uow_factory(engine)
    ensure_demo_source(factory, now=now)
    registry = ConnectorRegistry()
    registry.register(DemoConnector(clock=lambda: now))
    return ScanService(factory, registry, load_rules(), load_variants(), clock=lambda: now)


def test_demo_scan_persists_complete_provenance(scan_service, engine) -> None:
    from app.services.scan_sources import ScanTrigger

    result = scan_service.run(["demo-default"], ScanTrigger.DEMO)
    assert result.status == "succeeded"
    assert result.counts == {
        "observed": 3, "new": 3, "changed": 0, "unchanged": 0,
        "quarantined": 0, "failed": 0,
    }
    with Session(engine) as session:
        assert len(session.exec(select(SourcePosting)).all()) == 3
        assert len(session.exec(select(PostingSnapshot)).all()) == 3
        assert sorted(lead.fit_grade for lead in session.exec(select(JobLead)).all()) == [
            "A", "B", "D"
        ]
        assert len(session.exec(select(AnalysisFinding)).all()) == 12


def test_second_demo_scan_adds_only_unchanged_observations(scan_service, engine) -> None:
    from app.services.scan_sources import ScanTrigger

    scan_service.run(["demo-default"], ScanTrigger.DEMO)
    second = scan_service.run(["demo-default"], ScanTrigger.DEMO)
    assert second.counts["unchanged"] == 3
    with Session(engine) as session:
        assert len(session.exec(select(ScanObservation)).all()) == 6
        assert len(session.exec(select(PostingSnapshot)).all()) == 3
        assert len(session.exec(select(JobLead)).all()) == 3
        assert len(session.exec(select(AnalysisFinding)).all()) == 12


def _add_subscription(engine, source_id: str) -> None:
    factory = make_uow_factory(engine)
    now = datetime(2026, 8, 16, tzinfo=UTC)
    with factory() as uow:
        uow.sources.add_definition(SourceDefinition(
            id=source_id, adapter_kind=source_id, adapter_version="1", config_schema_version="1",
            display_name=source_id, credibility_tier="official_board", access_method="demo",
            enabled=True, policy_reviewed_at=now,
        ))
        uow.sources.add_subscription(SourceSubscription(
            id=f"{source_id}-default", source_definition_id=source_id,
            name=source_id, enabled=True,
        ))
        uow.commit()


def test_connector_failure_finishes_run_without_posting_rows(engine) -> None:
    from app.services.scan_sources import ScanService, ScanTrigger

    class FailingConnector:
        source_id = "failing"
        version = "1"
        config_schema_version = "1"
        capabilities = SourceCapabilities()

        def scan_safely(self, request, checkpoint, policy):
            raise RuntimeError("connector unavailable")

    _add_subscription(engine, "failing")
    registry = ConnectorRegistry()
    registry.register(FailingConnector())
    result = ScanService(
        make_uow_factory(engine), registry, load_rules(), load_variants(),
        clock=lambda: datetime(2026, 8, 16, tzinfo=UTC),
    ).run(["failing-default"], ScanTrigger.MANUAL)

    assert result.status == "failed"
    with Session(engine) as session:
        assert session.exec(select(ScanRun)).one().status == "failed"
        assert session.exec(select(SourcePosting)).all() == []


def test_mixed_source_invocation_persists_partial_status(engine) -> None:
    from app.services.demo_source import ensure_demo_source
    from app.services.scan_sources import ScanService, ScanTrigger

    now = datetime(2026, 8, 16, tzinfo=UTC)

    class FailingConnector:
        source_id = "failing-mixed"
        version = "1"
        config_schema_version = "1"
        capabilities = SourceCapabilities()

        def scan_safely(self, request, checkpoint, policy):
            del request, checkpoint, policy
            raise RuntimeError("connector unavailable")

    factory = make_uow_factory(engine)
    ensure_demo_source(factory, now=now)
    _add_subscription(engine, "failing-mixed")
    registry = ConnectorRegistry()
    registry.register(DemoConnector(clock=lambda: now))
    registry.register(FailingConnector())

    result = ScanService(
        factory, registry, load_rules(), load_variants(), clock=lambda: now,
    ).run(["demo-default", "failing-mixed-default"], ScanTrigger.MANUAL)

    assert result.status == "partial"
    assert [run.status for run in result.runs] == ["succeeded", "failed"]
    assert result.counts["new"] == 3
    assert result.counts["failed"] == 1
    with Session(engine) as session:
        assert session.exec(select(ScanInvocation)).one().status == "partial"


def test_secret_item_creates_only_safe_quarantine_observation(engine) -> None:
    from app.services.scan_sources import ScanService, ScanTrigger

    class UnsafeConnector:
        source_id = "unsafe"
        version = "1"
        config_schema_version = "1"
        capabilities = SourceCapabilities()

        def scan_safely(self, request, checkpoint, policy):
            return SafeScanPage(
                items=(QuarantinedPosting(
                    "secret_material", external_id="actual-secret"
                ),),
                response_metadata={},
            )

    _add_subscription(engine, "unsafe")
    registry = ConnectorRegistry()
    registry.register(UnsafeConnector())
    result = ScanService(
        make_uow_factory(engine), registry, load_rules(), load_variants(),
        clock=lambda: datetime(2026, 8, 16, tzinfo=UTC),
    ).run(["unsafe-default"], ScanTrigger.MANUAL)

    assert result.counts["quarantined"] == 1
    with Session(engine) as session:
        observation = session.exec(select(ScanObservation)).one()
        assert observation.outcome == "quarantined"
        assert observation.source_posting_id is None
        assert observation.posting_snapshot_id is None
        assert observation.safe_error_code == "secret_material"
        assert observation.external_id.startswith("quarantine-")
        serialized = (
            observation.model_dump_json()
            + session.exec(select(ScanRun)).one().model_dump_json()
        )
        assert "actual-secret" not in serialized
        assert "ordinary posting" not in serialized
        assert session.exec(select(PostingSnapshot)).all() == []
        assert session.exec(select(AnalysisFinding)).all() == []
        assert session.exec(select(OutboxEvent)).all() == []


def test_quarantine_page_detaches_from_mutated_connector_exception(engine) -> None:
    """Safe-page quarantine values retain the digest observed at the boundary."""
    from app.services.scan_sources import ScanService, ScanTrigger

    class MutatingConnector:
        source_id = "mutating-unsafe"
        version = "1"
        config_schema_version = "1"
        capabilities = SourceCapabilities()

        def scan_safely(self, request, checkpoint, policy):
            del request, checkpoint, policy
            error = QuarantinedPosting(
                "secret_material", external_id="actual-secret"
            )
            page = SafeScanPage(items=(error,), response_metadata={})
            error.external_id_hash = "forged"
            return page

    _add_subscription(engine, "mutating-unsafe")
    registry = ConnectorRegistry()
    registry.register(MutatingConnector())
    ScanService(
        make_uow_factory(engine), registry, load_rules(), load_variants(),
        clock=lambda: datetime(2026, 8, 16, tzinfo=UTC),
    ).run(["mutating-unsafe-default"], ScanTrigger.MANUAL)

    with Session(engine) as session:
        observation = session.exec(select(ScanObservation)).one()
        assert observation.external_id == f"quarantine-{sha256(b'actual-secret').hexdigest()}"


@pytest.mark.parametrize(
    ("code", "expected_code"),
    [
        ("secret_material", "secret_material"),
        ("text_too_large", "text_too_large"),
    ],
)
def test_quarantined_item_does_not_abort_later_safe_items(
    engine, code: str, expected_code: str,
) -> None:
    """Each connector item has an independent persistence boundary."""
    from app.services.scan_sources import ScanService, ScanTrigger

    now = datetime(2026, 8, 16, tzinfo=UTC)

    class MixedConnector:
        source_id = "mixed"
        version = "1"
        config_schema_version = "1"
        capabilities = SourceCapabilities()

        def scan_safely(self, request, checkpoint, policy):
            del request, checkpoint, policy
            safe_a = sanitize_posting(
                _load_demo_item("demo-a", "AI QA Engineer", "Right Skale", fetched_at=now),
                retained_fields=frozenset(),
            ).model_copy(update={"external_id": "mixed-a"})
            safe_d = sanitize_posting(
                _load_demo_item("demo-d", "Software Engineer", "Bay Area Tech", fetched_at=now),
                retained_fields=frozenset(),
            ).model_copy(update={"external_id": "mixed-d"})
            return SafeScanPage(
                items=(
                    safe_a,
                    QuarantinedPosting(code, external_id="actual-secret"),
                    safe_d,
                ),
                response_metadata={},
            )

    _add_subscription(engine, "mixed")
    registry = ConnectorRegistry()
    registry.register(MixedConnector())
    result = ScanService(
        make_uow_factory(engine), registry, load_rules(), load_variants(), clock=lambda: now,
    ).run(["mixed-default"], ScanTrigger.MANUAL)

    assert result.status == "succeeded"
    assert result.counts == {
        "observed": 3, "new": 2, "changed": 0, "unchanged": 0,
        "quarantined": 1, "failed": 0,
    }
    with Session(engine) as session:
        assert len(session.exec(select(SourcePosting)).all()) == 2
        observation = session.exec(select(ScanObservation).where(
            ScanObservation.outcome == "quarantined"
        )).one()
        assert observation.external_id.startswith("quarantine-")
        assert observation.safe_error_code == expected_code
        assert "actual-secret" not in observation.model_dump_json()


def test_raw_sanitizer_rejections_quarantine_independently_and_keep_later_items(
    engine, monkeypatch,
) -> None:
    """A JSON-limit or malformed-URL item cannot abort the rest of a raw connector page."""
    from app.services.demo_source import ensure_demo_source
    from app.services.scan_sources import ScanService, ScanTrigger
    from app.sources import demo

    now = datetime(2026, 8, 16, tzinfo=UTC)
    original_loader = demo._load_demo_item

    def mixed_loader(external_id, title, company, *, fetched_at):
        discovered = original_loader(external_id, title, company, fetched_at=fetched_at)
        if external_id == "demo-a":
            return discovered.model_copy(
                update={"raw_payload": {"description": "x" * (2 * 1024 * 1024)}}
            )
        if external_id == "demo-b":
            return discovered.model_copy(
                update={"canonical_url": "https://user:actual-secret@demo.invalid/jobs/demo-b"}
            )
        return discovered

    monkeypatch.setattr(demo, "_load_demo_item", mixed_loader)
    factory = make_uow_factory(engine)
    ensure_demo_source(factory, now=now)
    registry = ConnectorRegistry()
    registry.register(demo.DemoConnector(clock=lambda: now))

    result = ScanService(
        factory, registry, load_rules(), load_variants(), clock=lambda: now,
    ).run(["demo-default"], ScanTrigger.MANUAL)

    assert result.status == "succeeded"
    assert result.counts == {
        "observed": 3, "new": 1, "changed": 0, "unchanged": 0,
        "quarantined": 2, "failed": 0,
    }
    with Session(engine) as session:
        assert [row.external_id for row in session.exec(select(SourcePosting)).all()] == ["demo-d"]
        assert len(session.exec(select(PostingSnapshot)).all()) == 1
        assert len(session.exec(select(JobLead)).all()) == 1
        assert len(session.exec(select(AnalysisFinding)).all()) == 4
        assert len(session.exec(select(OutboxEvent)).all()) == 1
        quarantines = session.exec(
            select(ScanObservation).where(ScanObservation.outcome == "quarantined")
        ).all()
        assert {row.safe_error_code for row in quarantines} == {"json_too_large", "unsafe_url"}
        protected_state = "".join(row.model_dump_json() for row in quarantines)
        protected_state += session.exec(select(ScanRun)).one().model_dump_json()
        assert "actual-secret" not in protected_state
        assert "description" not in protected_state


def test_run_persists_valid_response_metadata(engine) -> None:
    """Connector metadata is validated before the running row receives it."""
    from app.services.scan_sources import ScanService, ScanTrigger

    class MetadataConnector:
        source_id = "metadata"
        version = "1"
        config_schema_version = "1"
        capabilities = SourceCapabilities()

        def scan_safely(self, request, checkpoint, policy):
            del request, checkpoint, policy
            return SafeScanPage(
                items=(), response_metadata={"page": 1, "request_id": "safe-demo-request"}
            )

    _add_subscription(engine, "metadata")
    registry = ConnectorRegistry()
    registry.register(MetadataConnector())
    result = ScanService(
        make_uow_factory(engine), registry, load_rules(), load_variants(),
        clock=lambda: datetime(2026, 8, 16, tzinfo=UTC),
    ).run(["metadata-default"], ScanTrigger.MANUAL)

    assert result.status == "succeeded"
    with Session(engine) as session:
        assert session.exec(select(ScanRun)).one().response_metadata == {
            "page": 1,
            "request_id": "safe-demo-request",
        }


def test_unsafe_response_metadata_fails_without_retaining_secret(engine) -> None:
    """Unsafe metadata becomes only the stable scan failure outcome."""
    from app.services.scan_sources import ScanService, ScanTrigger

    class UnsafeMetadataConnector:
        source_id = "unsafe-metadata"
        version = "1"
        config_schema_version = "1"
        capabilities = SourceCapabilities()

        def scan_safely(self, request, checkpoint, policy):
            del request, checkpoint, policy
            return SafeScanPage(
                items=(), response_metadata={"nested": {"accessToken": "actual-secret"}}
            )

    _add_subscription(engine, "unsafe-metadata")
    registry = ConnectorRegistry()
    registry.register(UnsafeMetadataConnector())
    result = ScanService(
        make_uow_factory(engine), registry, load_rules(), load_variants(),
        clock=lambda: datetime(2026, 8, 16, tzinfo=UTC),
    ).run(["unsafe-metadata-default"], ScanTrigger.MANUAL)

    assert result.status == "failed"
    with Session(engine) as session:
        run = session.exec(select(ScanRun)).one()
        assert run.response_metadata == {}
        assert "actual-secret" not in run.model_dump_json()


def test_changed_posting_preserves_human_workflow_state(engine) -> None:
    """A new content hash updates analysis without replacing user-owned state."""
    from app.services.scan_sources import ScanService, ScanTrigger

    now = datetime(2026, 8, 16, tzinfo=UTC)

    class ChangingConnector:
        source_id = "changing"
        version = "1"
        config_schema_version = "1"
        capabilities = SourceCapabilities()

        def __init__(self) -> None:
            self._calls = 0

        def scan_safely(self, request, checkpoint, policy):
            del request, checkpoint, policy
            self._calls += 1
            items = []
            for external_id, title, company in (
                ("demo-a", "AI QA Engineer", "Right Skale"),
                ("demo-b", "Senior SDET", "Quality First"),
                ("demo-d", "Software Engineer", "Bay Area Tech"),
            ):
                discovered = _load_demo_item(external_id, title, company, fetched_at=now)
                if self._calls == 2 and external_id == "demo-b":
                    discovered = discovered.model_copy(
                        update={"raw_text": discovered.raw_text + "\nUpdated requirement: pytest."}
                    )
                items.append(sanitize_posting(discovered, retained_fields=frozenset()))
            return SafeScanPage(items=tuple(items), response_metadata={})

    _add_subscription(engine, "changing")
    registry = ConnectorRegistry()
    registry.register(ChangingConnector())
    service = ScanService(
        make_uow_factory(engine), registry, load_rules(), load_variants(), clock=lambda: now,
    )
    service.run(["changing-default"], ScanTrigger.MANUAL)

    with Session(engine) as session:
        posting = session.exec(select(SourcePosting).where(
            SourcePosting.external_id == "demo-b"
        )).one()
        link = session.exec(select(JobLeadSourceLink).where(
            JobLeadSourceLink.source_posting_id == posting.id
        )).one()
        lead = session.get(JobLead, link.job_lead_id)
        assert lead is not None
        lead.status = ApplicationStatus.APPLIED
        lead.date_applied = date(2026, 8, 17)
        lead.follow_up_date = date(2026, 8, 24)
        lead.notes = "Human follow-up plan"
        session.add(lead)
        session.commit()
        first_snapshot = session.get(PostingSnapshot, link.current_snapshot_id)
        assert first_snapshot is not None
        first_snapshot_state = first_snapshot.model_dump(mode="json")
        lead_id = lead.id

    second = service.run(["changing-default"], ScanTrigger.MANUAL)

    assert second.counts == {
        "observed": 3, "new": 0, "changed": 1, "unchanged": 2,
        "quarantined": 0, "failed": 0,
    }
    with Session(engine) as session:
        assert len(session.exec(select(PostingSnapshot)).all()) == 4
        assert len(session.exec(select(JobLead)).all()) == 3
        assert len(session.exec(select(AnalysisFinding)).all()) == 16
        assert len(session.exec(select(AuditEvent)).all()) == 4
        assert len(session.exec(select(OutboxEvent)).all()) == 4
        unchanged_snapshot = session.get(PostingSnapshot, first_snapshot_state["id"])
        assert unchanged_snapshot is not None
        assert unchanged_snapshot.model_dump(mode="json") == first_snapshot_state
        lead = session.get(JobLead, lead_id)
        assert lead is not None
        assert lead.status is ApplicationStatus.APPLIED
        assert lead.date_applied == date(2026, 8, 17)
        assert lead.follow_up_date == date(2026, 8, 24)
        assert lead.notes == "Human follow-up plan"
        link = session.get(JobLeadSourceLink, lead_id)
        assert link is not None
        assert link.current_snapshot_id != first_snapshot_state["id"]
        assert len(session.exec(select(AnalysisFinding).where(
            AnalysisFinding.posting_snapshot_id == link.current_snapshot_id
        )).all()) == 4


def test_same_body_changed_title_and_company_create_new_immutable_analysis_inputs(engine) -> None:
    """Metadata consumed by analysis participates in snapshot and finding identity."""
    from app.services.scan_sources import ScanService, ScanTrigger

    now = datetime(2026, 8, 16, tzinfo=UTC)

    class MetadataChangingConnector:
        source_id = "metadata-changing"
        version = "1"
        config_schema_version = "1"
        capabilities = SourceCapabilities()

        def __init__(self) -> None:
            self._calls = 0

        def scan_safely(self, request, checkpoint, policy):
            del request, checkpoint, policy
            self._calls += 1
            title, company = (
                ("QA Engineer", "Example One")
                if self._calls == 1
                else ("Senior QA Engineer", "Example Two")
            )
            discovered = _load_demo_item("demo-a", title, company, fetched_at=now)
            return SafeScanPage(
                items=(sanitize_posting(discovered, retained_fields=frozenset()),),
                response_metadata={},
            )

    _add_subscription(engine, "metadata-changing")
    registry = ConnectorRegistry()
    registry.register(MetadataChangingConnector())
    service = ScanService(
        make_uow_factory(engine), registry, load_rules(), load_variants(), clock=lambda: now,
    )

    first = service.run(["metadata-changing-default"], ScanTrigger.MANUAL)
    second = service.run(["metadata-changing-default"], ScanTrigger.MANUAL)

    assert first.counts["new"] == 1
    assert second.counts["changed"] == 1
    with Session(engine) as session:
        snapshots = session.exec(select(PostingSnapshot).order_by(PostingSnapshot.created_at)).all()
        assert [(row.title, row.company) for row in snapshots] == [
            ("QA Engineer", "Example One"),
            ("Senior QA Engineer", "Example Two"),
        ]
        assert snapshots[0].original_content_hash != snapshots[1].original_content_hash
        posting = session.exec(select(SourcePosting)).one()
        link = session.exec(
            select(JobLeadSourceLink).where(JobLeadSourceLink.source_posting_id == posting.id)
        ).one()
        lead = session.get(JobLead, link.job_lead_id)
        assert lead is not None
        assert (lead.role_title, lead.company) == ("Senior QA Engineer", "Example Two")
        current_findings = session.exec(
            select(AnalysisFinding).where(
                AnalysisFinding.posting_snapshot_id == link.current_snapshot_id
            )
        ).all()
        assert len(current_findings) == 4
        for finding in current_findings:
            metadata = finding.input_manifest["consumed_metadata"]
            assert metadata["title"] == "Senior QA Engineer"
            assert metadata["company"] == "Example Two"
            inputs = session.exec(
                select(AnalysisFindingInput).where(
                    AnalysisFindingInput.analysis_finding_id == finding.id
                ).order_by(AnalysisFindingInput.position)
            ).all()
            assert [item.subject_type for item in inputs] == [
                "posting_snapshot", "posting_metadata"
            ]


def test_failure_after_snapshot_flush_rolls_back_only_current_posting(engine, monkeypatch) -> None:
    """A persistence error cannot leave a partial snapshot graph behind."""
    from app.services import scan_sources
    from app.services.scan_sources import ScanService, ScanTrigger

    now = datetime(2026, 8, 16, tzinfo=UTC)

    class StableConnector:
        source_id = "rollback"
        version = "1"
        config_schema_version = "1"
        capabilities = SourceCapabilities()

        def scan_safely(self, request, checkpoint, policy):
            del request, checkpoint, policy
            return SafeScanPage(
                items=tuple(
                    sanitize_posting(
                        _load_demo_item(external_id, title, company, fetched_at=now),
                        retained_fields=frozenset(),
                    )
                    for external_id, title, company in (
                        ("demo-a", "AI QA Engineer", "Right Skale"),
                        ("demo-b", "Senior SDET", "Quality First"),
                        ("demo-d", "Software Engineer", "Bay Area Tech"),
                    )
                ),
                response_metadata={},
            )

    original_analyze = scan_sources.analyze_posting

    def fail_after_snapshot(raw, *args, **kwargs):
        if raw.source_url == "https://demo.invalid/jobs/demo-b":
            raise RuntimeError("injected persistence failure")
        return original_analyze(raw, *args, **kwargs)

    monkeypatch.setattr(scan_sources, "analyze_posting", fail_after_snapshot)
    _add_subscription(engine, "rollback")
    registry = ConnectorRegistry()
    registry.register(StableConnector())
    result = ScanService(
        make_uow_factory(engine), registry, load_rules(), load_variants(), clock=lambda: now,
    ).run(["rollback-default"], ScanTrigger.MANUAL)

    assert result.status == "partial"
    with Session(engine) as session:
        assert session.exec(select(ScanRun)).one().status == "partial"
        assert session.exec(select(ScanInvocation)).one().status == "partial"
        postings = session.exec(select(SourcePosting)).all()
        persisted_ids = [posting.external_id for posting in postings]
        assert persisted_ids == ["demo-a"]
        assert len(session.exec(select(PostingSnapshot)).all()) == 1
        assert len(session.exec(select(JobLead)).all()) == 1
        assert len(session.exec(select(AnalysisFinding)).all()) == 4
        assert len(session.exec(select(AuditEvent)).all()) == 1
        assert len(session.exec(select(OutboxEvent)).all()) == 1
