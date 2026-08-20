"""Transactional cleanup of the offline demo graph only."""

from collections.abc import Callable, Sequence
from typing import Protocol

from pydantic import BaseModel, ConfigDict
from sqlmodel import select

from app.sources.demo import DEMO_SOURCE_ID
from app.tracker.models import ApplicationPacketRow, AuditEvent, JobLead
from app.tracker.recruiter_models import (
    AnalysisFinding,
    AnalysisFindingInput,
    JobLeadSourceLink,
    OutboxEvent,
    PostingSnapshot,
    ScanInvocation,
    ScanObservation,
    ScanRun,
    SourcePosting,
    SourceSubscription,
)
from app.tracker.uow import PostingUnitOfWork, UnitOfWorkFactory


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


class _IdRow(Protocol):
    id: str


class DemoResetService:
    """Delete only source-derived demo rows in one unit-of-work transaction."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        after_delete: Callable[[str], None] = lambda _table: None,
    ) -> None:
        self._uow_factory = uow_factory
        self._after_delete = after_delete

    def preview(self) -> DemoResetPlan:
        with self._uow_factory() as uow:
            return self._plan(uow)

    def reset(self) -> DemoResetResult:
        with self._uow_factory() as uow:
            plan = self._plan(uow)
            deleted_counts = self._delete_plan(uow, plan)
            uow.commit()
        return DemoResetResult(
            deleted_counts=deleted_counts,
            retained_packet_paths=plan.retained_packet_paths,
        )

    @staticmethod
    def _ids(rows: Sequence[_IdRow]) -> tuple[str, ...]:
        return tuple(sorted(str(row.id) for row in rows))

    def _plan(self, uow: PostingUnitOfWork) -> DemoResetPlan:
        session = uow.session
        subscriptions = list(session.exec(select(SourceSubscription).where(
            SourceSubscription.source_definition_id == DEMO_SOURCE_ID
        )).all())
        subscription_ids = {row.id for row in subscriptions}
        runs = list(session.exec(select(ScanRun)).all())
        demo_runs = [row for row in runs if row.subscription_id in subscription_ids]
        run_ids = {row.id for row in demo_runs}
        invocations = list(session.exec(select(ScanInvocation)).all())
        invocation_ids = {
            row.id for row in invocations
            if row.id in {run.invocation_id for run in demo_runs}
            and all(run.invocation_id != row.id or run.id in run_ids for run in runs)
        }
        postings = list(session.exec(select(SourcePosting).where(
            SourcePosting.source_definition_id == DEMO_SOURCE_ID
        )).all())
        posting_ids = {row.id for row in postings}
        snapshots = list(session.exec(select(PostingSnapshot)).all())
        demo_snapshots = [row for row in snapshots if row.source_posting_id in posting_ids]
        snapshot_ids = {row.id for row in demo_snapshots}
        links = list(session.exec(select(JobLeadSourceLink)).all())
        demo_links = [row for row in links if row.source_posting_id in posting_ids]
        lead_ids = {row.job_lead_id for row in demo_links}
        findings = list(session.exec(select(AnalysisFinding)).all())
        demo_findings = [
            row for row in findings
            if row.posting_snapshot_id in snapshot_ids or row.job_lead_id in lead_ids
        ]
        finding_ids = {row.id for row in demo_findings}
        inputs = list(session.exec(select(AnalysisFindingInput)).all())
        demo_inputs = [row for row in inputs if row.analysis_finding_id in finding_ids]
        observations = list(session.exec(select(ScanObservation)).all())
        demo_observations = [
            row for row in observations
            if row.scan_run_id in run_ids or row.source_posting_id in posting_ids
        ]
        packets = list(session.exec(select(ApplicationPacketRow)).all())
        demo_packets = [row for row in packets if row.job_lead_id in lead_ids]
        audits = list(session.exec(select(AuditEvent)).all())
        demo_audits = [row for row in audits if row.job_lead_id in lead_ids]
        outbox_rows = list(session.exec(select(OutboxEvent)).all())
        demo_outbox = [
            row for row in outbox_rows
            if row.aggregate_id in lead_ids or row.aggregate_id in posting_ids
        ]
        return DemoResetPlan(
            posting_ids=tuple(sorted(posting_ids)),
            snapshot_ids=tuple(sorted(snapshot_ids)),
            finding_ids=tuple(sorted(finding_ids)),
            finding_input_ids=self._ids(demo_inputs),
            observation_ids=self._ids(demo_observations),
            run_ids=tuple(sorted(run_ids)),
            invocation_ids=tuple(sorted(invocation_ids)),
            lead_ids=tuple(sorted(lead_ids)),
            link_ids=tuple(sorted(row.job_lead_id for row in demo_links)),
            packet_ids=self._ids(demo_packets),
            audit_ids=self._ids(demo_audits),
            outbox_ids=self._ids(demo_outbox),
            retained_packet_paths=tuple(sorted(
                row.export_path for row in demo_packets if row.export_path is not None
            )),
        )

    def _delete_plan(self, uow: PostingUnitOfWork, plan: DemoResetPlan) -> dict[str, int]:
        session = uow.session
        targets: list[tuple[str, type[object], tuple[str, ...]]] = [
            ("application_packet", ApplicationPacketRow, plan.packet_ids),
            ("analysis_finding_input", AnalysisFindingInput, plan.finding_input_ids),
            ("analysis_finding", AnalysisFinding, plan.finding_ids),
            ("scan_observation", ScanObservation, plan.observation_ids),
            ("outbox_event", OutboxEvent, plan.outbox_ids),
            ("audit_event", AuditEvent, plan.audit_ids),
            ("job_lead_source_link", JobLeadSourceLink, plan.link_ids),
            ("job_lead", JobLead, plan.lead_ids),
            ("posting_snapshot", PostingSnapshot, plan.snapshot_ids),
            ("source_posting", SourcePosting, plan.posting_ids),
            ("scan_run", ScanRun, plan.run_ids),
            ("scan_invocation", ScanInvocation, plan.invocation_ids),
        ]
        deleted: dict[str, int] = {}
        for table, model, ids in targets:
            for row_id in ids:
                row = session.get(model, row_id)
                if row is not None:
                    session.delete(row)
            session.flush()
            deleted[table] = len(ids)
            self._after_delete(table)
        return deleted
