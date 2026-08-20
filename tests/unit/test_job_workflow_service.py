"""Behavioral tests for the audited recruiter status workflow and reset service."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine, select

from app.domain.enums import ApplicationStatus
from app.services.demo_reset import DemoResetService
from app.services.demo_source import ensure_demo_source
from app.services.job_workflow_service import JobWorkflowService
from app.services.scan_sources import ScanService, ScanTrigger
from app.sources.demo import DemoConnector
from app.sources.registry import ConnectorRegistry
from app.tracker.models import AuditEvent, JobLead
from app.tracker.recruiter_models import AnalysisFinding, OutboxEvent, SourcePosting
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
def uow_factory(engine):
    return make_uow_factory(engine)


def _scan_demo(uow_factory) -> None:
    from app.documents.resume_variant_selector import load_variants
    from app.scoring.scoring_rules import load_rules

    now = datetime(2026, 8, 20, tzinfo=UTC)
    ensure_demo_source(uow_factory, now=now)
    registry = ConnectorRegistry()
    registry.register(DemoConnector())
    service = ScanService(uow_factory, registry, load_rules(), load_variants(), clock=lambda: now)
    service.run(["demo-default"], ScanTrigger.DEMO)


def test_status_change_persists_audit_and_outbox_in_one_workflow(engine, uow_factory) -> None:
    """Removing either event side effect breaks the externally auditable status change."""
    _scan_demo(uow_factory)
    with Session(engine) as session:
        lead = session.exec(select(JobLead).order_by(JobLead.id)).first()
        assert lead is not None
        job_id = lead.id

    workflow = JobWorkflowService(
        uow_factory,
        clock=lambda: datetime(2026, 8, 20, tzinfo=UTC),
    )
    result = workflow.change_status(job_id, ApplicationStatus.REVIEWED)

    assert result.previous is ApplicationStatus.NEW
    assert result.current is ApplicationStatus.REVIEWED
    with Session(engine) as session:
        assert session.get(JobLead, job_id).status is ApplicationStatus.REVIEWED
        audit = session.exec(select(AuditEvent).where(AuditEvent.job_lead_id == job_id)).all()
        outbox = session.exec(select(OutboxEvent).where(OutboxEvent.aggregate_id == job_id)).all()
    assert any(row.event_type == "status_changed" for row in audit)
    assert any(row.event_type == "job.status_changed" for row in outbox)


def test_demo_reset_failure_rolls_back_every_delete(engine, uow_factory) -> None:
    """A partial reset must roll back rather than destroy an inspectable demo graph."""
    _scan_demo(uow_factory)
    reset = DemoResetService(
        uow_factory,
        after_delete=lambda table: (_ for _ in ()).throw(RuntimeError(table))
        if table == "analysis_finding"
        else None,
    )
    before = reset.preview()

    with pytest.raises(RuntimeError, match="analysis_finding"):
        reset.reset()

    assert reset.preview() == before
    with Session(engine) as session:
        assert len(session.exec(select(SourcePosting)).all()) == 3
        assert len(session.exec(select(AnalysisFinding)).all()) > 0


def test_demo_reset_retains_manual_leads(engine, uow_factory) -> None:
    """Demo cleanup must never erase a lead that has no demo source link."""
    _scan_demo(uow_factory)
    with Session(engine) as session:
        manual = JobLead(source="manual", description_raw="manual", description_clean="manual")
        session.add(manual)
        session.commit()
        manual_id = manual.id

    result = DemoResetService(uow_factory).reset()

    assert result.deleted_counts["source_posting"] == 3
    with Session(engine) as session:
        assert session.get(JobLead, manual_id) is not None
        assert session.exec(select(SourcePosting)).all() == []
