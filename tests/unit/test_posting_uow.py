"""Transaction-boundary tests for the recruiter posting unit of work."""

import pytest
from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine, select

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
from app.tracker.uow import PostingUnitOfWork, make_uow_factory


@pytest.fixture
def engine():
    engine = create_engine("sqlite://")
    def enable_foreign_keys(connection, _) -> None:
        connection.execute("PRAGMA foreign_keys=ON")

    event.listen(engine, "connect", enable_foreign_keys)
    SQLModel.metadata.create_all(engine)
    return engine


@pytest.fixture
def uow_factory(engine):
    return make_uow_factory(engine)


def source_definition() -> SourceDefinition:
    return SourceDefinition(
        id="demo", adapter_kind="demo", adapter_version="1", config_schema_version="1",
        display_name="Demo", credibility_tier="demo", access_method="demo",
    )


def add_complete_graph(uow) -> None:
    definition = uow.sources.add_definition(source_definition())
    subscription = uow.sources.add_subscription(
        SourceSubscription(id="subscription", source_definition_id=definition.id, name="Demo")
    )
    invocation = uow.scans.add_invocation(ScanInvocation(id="invocation", trigger="test"))
    run = uow.scans.add_run(ScanRun(
        id="run", invocation_id=invocation.id, subscription_id=subscription.id,
        adapter_version="1", config_schema_version="1",
    ))
    posting = uow.postings.add_posting(SourcePosting(
        id="posting", source_definition_id=definition.id, external_id="external",
        canonical_url="https://demo.invalid/jobs/external",
    ))
    snapshot = uow.postings.add_snapshot(PostingSnapshot(
        id="snapshot", source_posting_id=posting.id, redacted_text="safe", normalized_text="safe",
        original_content_hash="original", stored_content_hash="stored", fetched_at=run.started_at,
    ))
    lead = uow.postings.add_lead(
        JobLead(id="lead", source="demo", description_raw="safe", description_clean="safe")
    )
    uow.postings.add_link(JobLeadSourceLink(
        job_lead_id=lead.id, source_posting_id=posting.id, current_snapshot_id=snapshot.id,
    ))
    uow.postings.add_observation(ScanObservation(
        id="observation", scan_run_id=run.id, source_posting_id=posting.id,
        posting_snapshot_id=snapshot.id, external_id=posting.external_id, outcome="new",
    ))
    finding = uow.findings.add_finding(AnalysisFinding(
        id="finding", analysis_key="key", posting_snapshot_id=snapshot.id, producer_key="rules",
        producer_version="1", output_schema_version="1", input_manifest={}, payload={},
    ), [
        AnalysisFindingInput(
            analysis_finding_id="finding", position=0, subject_type="snapshot",
            subject_id=snapshot.id, content_hash="stored",
        )
    ])
    assert finding.id == "finding"
    uow.events.add_audit(AuditEvent(id="audit", event_type="job_imported"))
    uow.events.add_outbox(
        OutboxEvent(
            id="outbox", event_type="posting", aggregate_type="posting",
            aggregate_id=posting.id, aggregate_hash="stored",
        )
    )


def test_repositories_flush_without_committing(engine, uow_factory) -> None:
    with uow_factory() as uow:
        uow.sources.add_definition(source_definition())
        assert uow.sources.get_definition("demo") is not None
    with Session(engine) as verify:
        assert verify.get(SourceDefinition, "demo") is None


def test_uow_rolls_back_complete_posting_graph(engine, uow_factory) -> None:
    with pytest.raises(RuntimeError), uow_factory() as uow:
        add_complete_graph(uow)
        raise RuntimeError("failure injection")
    with Session(engine) as verify:
        for model in (SourceDefinition, SourceSubscription, ScanInvocation, ScanRun, SourcePosting,
                      PostingSnapshot, ScanObservation, AnalysisFinding, AnalysisFindingInput,
                      JobLeadSourceLink, JobLead, AuditEvent, OutboxEvent):
            assert verify.exec(select(model)).all() == []


def test_uow_rolls_back_when_an_exception_follows_commit_request(engine, uow_factory) -> None:
    with pytest.raises(RuntimeError), uow_factory() as uow:
        add_complete_graph(uow)
        uow.commit()
        raise RuntimeError("failure after commit request")
    with Session(engine) as verify:
        assert verify.exec(select(SourceDefinition)).all() == []
        assert verify.exec(select(OutboxEvent)).all() == []


def test_uow_commit_persists_complete_posting_graph(engine, uow_factory) -> None:
    with uow_factory() as uow:
        add_complete_graph(uow)
        uow.commit()
    with Session(engine) as verify:
        assert len(verify.exec(select(PostingSnapshot)).all()) == 1
        assert len(verify.exec(select(OutboxEvent)).all()) == 1


def test_uow_commit_failure_rolls_back_and_closes_session() -> None:
    class FailingSession:
        rolled_back = False
        closed = False

        def commit(self) -> None:
            raise RuntimeError("commit failed")

        def rollback(self) -> None:
            self.rolled_back = True

        def close(self) -> None:
            self.closed = True

    session = FailingSession()
    uow = PostingUnitOfWork(lambda: session)  # type: ignore[arg-type]

    with pytest.raises(RuntimeError, match="commit failed"), uow:
        uow.commit()

    assert session.rolled_back is True
    assert session.closed is True
