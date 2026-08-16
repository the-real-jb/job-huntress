from datetime import date, datetime

from pydantic import BaseModel, Field

from app.domain.enums import ContractType, RemoteStatus


class ExtractionNote(BaseModel):
    field: str
    reason: str
    # True (the default) means the rules engine looked for this field and
    # could not find it. False means the field was never attempted at all
    # (e.g. `company`, which has no reliable rules-based signal) -- a
    # structural distinction downstream consumers can rely on instead of
    # pattern-matching `reason` prose, which is free text and may be
    # reworded at any time.
    attempted: bool = True


class RawSource(BaseModel):
    source: str
    source_url: str | None = None
    raw_text: str
    fetched_at: datetime = Field(default_factory=datetime.now)


class Compensation(BaseModel):
    text: str | None = None
    min_hourly: float | None = None
    max_hourly: float | None = None
    annual_min: float | None = None
    annual_max: float | None = None


class AlertPosting(BaseModel):
    """A single job posting extracted from a job-alert email digest.

    Carries only what the alert itself stated -- title, company, location,
    and the link -- and never more; `app.ingest.email_alerts.parse_alert_
    email` must not guess or fabricate a missing field. `source` is the
    alert *provider* that sent the digest (e.g. "linkedin", "indeed",
    "dice", "google_alerts", "generic"), which is a different concept from
    `app.ingest.source_normalizer.normalize_source`'s board label for
    `url` -- a Google Alert can link to a Greenhouse posting, so the two
    labels commonly disagree, and both are meaningful for their own
    purpose.
    """

    title: str
    company: str | None = None
    location: str | None = None
    url: str | None = None
    source: str


class ParsedJob(BaseModel):
    role_title: str | None = None
    company: str | None = None
    location: str | None = None
    remote_status: RemoteStatus = RemoteStatus.UNKNOWN
    contract_type: ContractType = ContractType.UNKNOWN
    compensation: Compensation = Field(default_factory=Compensation)
    description_raw: str
    description_clean: str
    date_posted: date | None = None
    matched_skills: dict[str, list[str]] = Field(default_factory=dict)
    extraction_notes: list[ExtractionNote] = Field(default_factory=list)
