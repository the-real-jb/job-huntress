"""Persistence mapping for public event drafts."""

from app.domain.events import PublicEventDraft
from app.tracker.recruiter_models import OutboxEvent


def outbox_row(draft: PublicEventDraft) -> OutboxEvent:
    """Materialize an outbox row without widening the public payload allowlist."""
    payload = draft.payload.model_dump(mode="json")
    return OutboxEvent(
        event_type=draft.event_type,
        aggregate_type=draft.aggregate_type,
        aggregate_id=draft.aggregate_id,
        aggregate_hash=draft.aggregate_hash,
        payload={"occurred_at": draft.occurred_at.isoformat(), **payload},
    )
