import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.domain.enums import ApplicationStatus


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


class JobLead(SQLModel, table=True):
    id: str = Field(default_factory=_new_id, primary_key=True)
    source: str
    source_url: str | None = None
    role_title: str | None = None
    company: str | None = None
    location: str | None = None
    remote_status: str | None = None
    contract_type: str | None = None
    compensation_text: str | None = None
    min_hourly_rate: float | None = None
    max_hourly_rate: float | None = None
    annual_salary_min: float | None = None
    annual_salary_max: float | None = None
    description_raw: str
    description_clean: str
    date_found: date = Field(default_factory=date.today)
    date_posted: date | None = None
    date_applied: date | None = None
    follow_up_date: date | None = None
    status: ApplicationStatus = ApplicationStatus.NEW
    fit_score: int | None = None
    fit_grade: str | None = None
    resume_variant: str | None = None
    risk_level: str | None = None
    red_flags: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    matched_keywords: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    missing_keywords: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    score_breakdown: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    notes: str | None = None


class ApplicationPacketRow(SQLModel, table=True):
    id: str = Field(default_factory=_new_id, primary_key=True)
    job_lead_id: str = Field(foreign_key="joblead.id", index=True)
    resume_variant: str
    tailored_summary: str
    recruiter_message: str
    cover_letter: str | None = None
    application_notes: str = ""
    created_at: datetime = Field(default_factory=datetime.now)
    export_path: str | None = None


class AuditEvent(SQLModel, table=True):
    id: str = Field(default_factory=_new_id, primary_key=True)
    event_type: str = Field(index=True)
    job_lead_id: str | None = Field(default=None, index=True)
    payload: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=datetime.now)


class SchemaVersion(SQLModel, table=True):
    id: int = Field(default=1, primary_key=True)
    version: int = 1


class EmailScanState(SQLModel, table=True):
    """The last IMAP UID `scan` has already processed for one (host, user,
    folder) triple.

    This -- not a general job queue -- is deliberately the entire
    persistence footprint `scan`'s IMAP side needs: `email_alerts.
    MailSource.fetch_since` takes `since_uid` and returns only messages
    with a strictly greater UID, so remembering one integer per mailbox
    folder is enough to avoid re-parsing the whole folder on every run.
    Cross-message deduplication (the same posting re-sent in tomorrow's
    digest) is a completely separate concern already handled by
    `app.ingest.dedupe.find_existing` against `JobLead`, not by this table.
    """

    __tablename__ = "email_scan_state"
    __table_args__ = (UniqueConstraint("imap_host", "imap_user", "folder"),)

    id: str = Field(default_factory=_new_id, primary_key=True)
    imap_host: str
    imap_user: str
    folder: str
    last_seen_uid: int = 0
    last_scanned_at: datetime = Field(default_factory=datetime.now)
