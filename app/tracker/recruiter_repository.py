"""Flush-only repositories for the atomic recruiter posting workflow."""

from collections.abc import Sequence

from sqlmodel import Session, col, select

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


class _Repository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def _save(self, row: object) -> object:
        self.session.add(row)
        self.session.flush()
        return row


class SourceRepository(_Repository):
    def get_definition(self, source_id: str) -> SourceDefinition | None:
        return self.session.get(SourceDefinition, source_id)

    def get_subscription(self, subscription_id: str) -> SourceSubscription | None:
        return self.session.get(SourceSubscription, subscription_id)

    def list_enabled_subscriptions(self, source_id: str | None = None) -> list[SourceSubscription]:
        statement = select(SourceSubscription).where(col(SourceSubscription.enabled).is_(True))
        if source_id is not None:
            statement = statement.where(SourceSubscription.source_definition_id == source_id)
        return list(self.session.exec(statement).all())

    def add_definition(self, row: SourceDefinition) -> SourceDefinition:
        return self._save(row)  # type: ignore[return-value]

    def add_subscription(self, row: SourceSubscription) -> SourceSubscription:
        return self._save(row)  # type: ignore[return-value]


class ScanRepository(_Repository):
    def add_invocation(self, row: ScanInvocation) -> ScanInvocation:
        return self._save(row)  # type: ignore[return-value]

    def add_run(self, row: ScanRun) -> ScanRun:
        return self._save(row)  # type: ignore[return-value]

    def get_run(self, run_id: str) -> ScanRun | None:
        return self.session.get(ScanRun, run_id)


class PostingRepository(_Repository):
    def get_lead(self, lead_id: str) -> JobLead | None:
        return self.session.get(JobLead, lead_id)

    def list_leads(self) -> list[JobLead]:
        statement = select(JobLead).order_by(col(JobLead.fit_score).desc(), JobLead.id)
        return list(self.session.exec(statement).all())

    def get_by_external_identity(self, source_id: str, external_id: str) -> SourcePosting | None:
        statement = select(SourcePosting).where(
            SourcePosting.source_definition_id == source_id,
            SourcePosting.external_id == external_id,
        )
        return self.session.exec(statement).first()

    def find_snapshot(self, posting_id: str, original_hash: str) -> PostingSnapshot | None:
        return self.session.exec(select(PostingSnapshot).where(
            PostingSnapshot.source_posting_id == posting_id,
            PostingSnapshot.original_content_hash == original_hash,
        )).first()

    def add_posting(self, row: SourcePosting) -> SourcePosting:
        return self._save(row)  # type: ignore[return-value]

    def add_snapshot(self, row: PostingSnapshot) -> PostingSnapshot:
        return self._save(row)  # type: ignore[return-value]

    def add_observation(self, row: ScanObservation) -> ScanObservation:
        return self._save(row)  # type: ignore[return-value]

    def add_lead(self, row: JobLead) -> JobLead:
        return self._save(row)  # type: ignore[return-value]

    def add_link(self, row: JobLeadSourceLink) -> JobLeadSourceLink:
        return self._save(row)  # type: ignore[return-value]

    def get_link_by_lead(self, lead_id: str) -> JobLeadSourceLink | None:
        return self.session.get(JobLeadSourceLink, lead_id)

    def save_link(self, row: JobLeadSourceLink) -> JobLeadSourceLink:
        return self._save(row)  # type: ignore[return-value]

    def get_lead_by_source_posting(self, posting_id: str) -> JobLead | None:
        return self.session.exec(select(JobLead).join(JobLeadSourceLink).where(
            JobLeadSourceLink.source_posting_id == posting_id
        )).first()

    def save_lead(self, row: JobLead) -> JobLead:
        return self._save(row)  # type: ignore[return-value]


class FindingRepository(_Repository):
    def get_finding(self, analysis_key: str) -> AnalysisFinding | None:
        return self.session.exec(select(AnalysisFinding).where(
            AnalysisFinding.analysis_key == analysis_key
        )).first()

    def add_finding(
        self, row: AnalysisFinding, inputs: Sequence[AnalysisFindingInput]
    ) -> AnalysisFinding:
        self._save(row)
        for item in inputs:
            self._save(item)
        return row


class EventRepository(_Repository):
    def add_audit(self, row: AuditEvent) -> AuditEvent:
        return self._save(row)  # type: ignore[return-value]

    def add_outbox(self, row: OutboxEvent) -> OutboxEvent:
        return self._save(row)  # type: ignore[return-value]
