"""Public, allowlisted event drafts for recruiter-console persistence."""

from datetime import datetime
from typing import Literal, TypeAlias

from pydantic import BaseModel, ConfigDict

from app.domain.content_hash import canonical_json_hash


class PostingObservedPayload(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    snapshot_id: str
    outcome: Literal["new", "changed", "unchanged"]


class StatusChangedPayload(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_posting_id: str | None
    previous: str
    current: str


class PostingObservedEventDraft(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    event_type: Literal["posting.observed"] = "posting.observed"
    aggregate_type: Literal["source_posting"] = "source_posting"
    aggregate_id: str
    aggregate_hash: str
    occurred_at: datetime
    payload: PostingObservedPayload


class StatusChangedEventDraft(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    event_type: Literal["job.status_changed"] = "job.status_changed"
    aggregate_type: Literal["job_lead"] = "job_lead"
    aggregate_id: str
    aggregate_hash: str
    occurred_at: datetime
    payload: StatusChangedPayload


PublicEventDraft: TypeAlias = PostingObservedEventDraft | StatusChangedEventDraft


def posting_observed_event(
    *, posting_id: str, snapshot_id: str, snapshot_hash: str,
    outcome: Literal["new", "changed", "unchanged"], now: datetime,
) -> PostingObservedEventDraft:
    return PostingObservedEventDraft(
        aggregate_id=posting_id,
        aggregate_hash=snapshot_hash,
        occurred_at=now,
        payload=PostingObservedPayload(snapshot_id=snapshot_id, outcome=outcome),
    )


def status_changed_event(
    *, job_id: str, posting_id: str | None, previous: str, current: str, now: datetime,
) -> StatusChangedEventDraft:
    return StatusChangedEventDraft(
        aggregate_id=job_id,
        aggregate_hash=canonical_json_hash({"job_id": job_id, "status": current}),
        occurred_at=now,
        payload=StatusChangedPayload(
            source_posting_id=posting_id,
            previous=previous,
            current=current,
        ),
    )
