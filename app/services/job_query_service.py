"""Read-only projections for recruiter-console job commands."""

from __future__ import annotations

import builtins
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine
from sqlmodel import Session, col, select

from app.domain.enums import ApplicationStatus, Grade
from app.security.persisted_value_policy import JsonValue
from app.tracker.models import JobLead
from app.tracker.recruiter_models import (
    AnalysisFinding,
    AnalysisFindingInput,
    JobLeadSourceLink,
    PostingSnapshot,
    SourcePosting,
)


class JobNotFound(LookupError):
    """Raised when a job reference cannot be resolved."""


class AmbiguousJobReference(ValueError):
    """Raised for a bare external ID that names more than one source posting."""


class JobListQuery(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: ApplicationStatus | None = None
    grade: Grade | None = None
    limit: int = Field(default=100, ge=1, le=1000)


class JobSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    source_id: str
    source_external_id: str | None
    title: str | None
    company: str | None
    grade: str | None
    score: int | None
    risk: str | None
    scoring_status: Literal["scored", "unscored"] = "scored"
    provenance_status: Literal["present", "absent"] = "present"
    status: str
    posted_at: date | None
    first_seen_at: datetime | None


class JobDetail(JobSummary):
    snapshot_id: str | None
    snapshot_hash: str | None
    source_url: str | None
    redacted_excerpt: str
    score_breakdown: list[dict[str, JsonValue]]
    matched_skills: list[str]
    missing_skills: list[str]
    red_flags: list[str]
    resume_variant: str | None
    finding_provenance: list[dict[str, JsonValue]]


class JobQueryService:
    """Load stable recruiter projections without exposing mutable ORM rows."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def list(self, query: JobListQuery) -> list[JobSummary]:
        return self._list_summaries(
            status=query.status,
            grade=query.grade,
            limit=query.limit,
        )

    def _list_summaries(
        self,
        *,
        status: ApplicationStatus | None,
        grade: Grade | None,
        limit: int | None,
    ) -> builtins.list[JobSummary]:
        with Session(self._engine) as session:
            statement = select(JobLead)
            if status is not None:
                statement = statement.where(JobLead.status == status)
            if grade is not None:
                statement = statement.where(JobLead.fit_grade == grade.value)
            statement = statement.order_by(col(JobLead.fit_score).desc(), JobLead.id)
            if limit is not None:
                statement = statement.limit(limit)
            leads = list(session.exec(statement).all())
            links = {
                row.job_lead_id: row
                for row in session.exec(select(JobLeadSourceLink).where(
                    col(JobLeadSourceLink.job_lead_id).in_([lead.id for lead in leads])
                )).all()
            } if leads else {}
            posting_ids = [row.source_posting_id for row in links.values()]
            postings = {
                row.id: row
                for row in session.exec(select(SourcePosting).where(
                    col(SourcePosting.id).in_(posting_ids)
                )).all()
            } if posting_ids else {}
            return [
                JobSummary(
                    id=lead.id,
                    source_id=(
                        postings[links[lead.id].source_posting_id].source_definition_id
                        if lead.id in links and links[lead.id].source_posting_id in postings
                        else lead.source
                    ),
                    source_external_id=(
                        postings[links[lead.id].source_posting_id].external_id
                        if lead.id in links and links[lead.id].source_posting_id in postings
                        else None
                    ),
                    title=lead.role_title,
                    company=lead.company,
                    grade=lead.fit_grade,
                    score=lead.fit_score,
                    risk=lead.risk_level,
                    scoring_status=self._scoring_status(lead),
                    provenance_status=(
                        "present"
                        if lead.id in links and links[lead.id].source_posting_id in postings
                        else "absent"
                    ),
                    status=lead.status.value,
                    posted_at=lead.date_posted,
                    first_seen_at=(
                        postings[links[lead.id].source_posting_id].first_seen_at
                        if lead.id in links and links[lead.id].source_posting_id in postings
                        else None
                    ),
                )
                for lead in leads
            ]

    def resolve_ref(self, job_ref: str) -> str:
        """Resolve a lead ID, ``source:external`` alias, or unique external ID."""
        with Session(self._engine) as session:
            if session.get(JobLead, job_ref) is not None:
                return job_ref
            if ":" in job_ref:
                source_id, external_id = job_ref.split(":", maxsplit=1)
                posting = session.exec(select(SourcePosting).where(
                    SourcePosting.source_definition_id == source_id,
                    SourcePosting.external_id == external_id,
                )).first()
                if posting is not None:
                    link = session.exec(select(JobLeadSourceLink).where(
                        JobLeadSourceLink.source_posting_id == posting.id
                    )).first()
                    if link is not None:
                        return link.job_lead_id
                raise JobNotFound(job_ref)
            postings = list(session.exec(select(SourcePosting).where(
                SourcePosting.external_id == job_ref
            )).all())
            if not postings:
                raise JobNotFound(job_ref)
            if len(postings) > 1:
                aliases = ", ".join(sorted(
                    f"{item.source_definition_id}:{item.external_id}" for item in postings
                ))
                raise AmbiguousJobReference(
                    f"Ambiguous job reference {job_ref!r}; choose: {aliases}"
                )
            link = session.exec(select(JobLeadSourceLink).where(
                JobLeadSourceLink.source_posting_id == postings[0].id
            )).first()
            if link is None:
                raise JobNotFound(job_ref)
            return link.job_lead_id

    def show(self, job_ref: str) -> JobDetail:
        return self._load_detail(self.resolve_ref(job_ref))

    def list_details(self, *, limit: int | None = 100) -> builtins.list[JobDetail]:
        summaries = self._list_summaries(status=None, grade=None, limit=limit)
        return [self._load_detail(item.id) for item in summaries]

    def _load_detail(self, lead_id: str) -> JobDetail:
        with Session(self._engine) as session:
            lead = session.get(JobLead, lead_id)
            link = session.get(JobLeadSourceLink, lead_id)
            if lead is None:
                raise JobNotFound(lead_id)
            if link is None:
                return self._legacy_detail(lead)
            posting = session.get(SourcePosting, link.source_posting_id)
            snapshot = session.get(PostingSnapshot, link.current_snapshot_id)
            if posting is None or snapshot is None:
                raise JobNotFound(lead_id)
            provenance: list[dict[str, JsonValue]] = []
            findings = session.exec(select(AnalysisFinding).where(
                AnalysisFinding.job_lead_id == lead_id
            ).order_by("id")).all()
            for finding in findings:
                inputs = session.exec(select(AnalysisFindingInput).where(
                    AnalysisFindingInput.analysis_finding_id == finding.id
                ).order_by("position")).all()
                provenance.append({
                    "finding_id": finding.id,
                    "kind": finding.kind,
                    "producer_key": finding.producer_key,
                    "producer_version": finding.producer_version,
                    "input_ids": [item.id for item in inputs],
                })
            return JobDetail(
                id=lead.id,
                source_id=posting.source_definition_id,
                source_external_id=posting.external_id,
                title=lead.role_title,
                company=lead.company,
                grade=lead.fit_grade,
                score=lead.fit_score,
                risk=lead.risk_level,
                scoring_status=self._scoring_status(lead),
                provenance_status="present",
                status=lead.status.value,
                posted_at=lead.date_posted,
                first_seen_at=posting.first_seen_at,
                snapshot_id=snapshot.id,
                snapshot_hash=snapshot.stored_content_hash,
                source_url=posting.canonical_url,
                redacted_excerpt=snapshot.redacted_text[:500],
                score_breakdown=lead.score_breakdown,
                matched_skills=lead.matched_keywords,
                missing_skills=lead.missing_keywords,
                red_flags=lead.red_flags,
                resume_variant=lead.resume_variant,
                finding_provenance=provenance,
            )

    @staticmethod
    def _scoring_status(lead: JobLead) -> Literal["scored", "unscored"]:
        if lead.fit_grade is None or lead.fit_score is None or lead.risk_level is None:
            return "unscored"
        return "scored"

    @classmethod
    def _legacy_detail(cls, lead: JobLead) -> JobDetail:
        return JobDetail(
            id=lead.id,
            source_id=lead.source,
            source_external_id=None,
            title=lead.role_title,
            company=lead.company,
            grade=lead.fit_grade,
            score=lead.fit_score,
            risk=lead.risk_level,
            scoring_status=cls._scoring_status(lead),
            provenance_status="absent",
            status=lead.status.value,
            posted_at=lead.date_posted,
            first_seen_at=None,
            snapshot_id=None,
            snapshot_hash=None,
            source_url=lead.source_url,
            redacted_excerpt=lead.description_clean[:500],
            score_breakdown=lead.score_breakdown,
            matched_skills=lead.matched_keywords,
            missing_skills=lead.missing_keywords,
            red_flags=lead.red_flags,
            resume_variant=lead.resume_variant,
            finding_provenance=[],
        )
