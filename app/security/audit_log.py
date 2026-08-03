"""Append-only audit trail for the eight events the plan's security spec
names. Every write goes through `redact` first: the audit log must be
truthful about *what happened* without ever persisting raw PII, and it must
never silently drop an event -- a sparse or ordinary-text payload is
recorded as-is, not discarded.
"""

from enum import Enum
from typing import Any

from app.security.pii_redaction import redact
from app.tracker.models import AuditEvent
from app.tracker.repository import JobRepository


class EventType(str, Enum):
    JOB_IMPORTED = "job_imported"
    JOB_SCORED = "job_scored"
    PACKET_GENERATED = "packet_generated"
    RESUME_VARIANT_SELECTED = "resume_variant_selected"
    MESSAGE_GENERATED = "message_generated"
    STATUS_CHANGED = "status_changed"
    FOLLOW_UP_DUE = "follow_up_due"
    APPLICATION_MARKED_SUBMITTED = "application_marked_submitted"


def _redact_value(value: Any) -> Any:
    """Recurse through dicts/lists/tuples/sets redacting string leaves;
    every other type (int, float, bool, None, ...) is returned unchanged so
    payload data the user needs to read back later survives intact.

    `tuple` and `set` are normalized to `list` on the way out rather than
    preserved as-is: the JSON column they land in has no native tuple or
    set type, so SQLAlchemy would silently coerce them to a list on
    persistence anyway (a set would additionally lose its guaranteed
    ordering). Redacting element-wise and returning a `list` makes the
    in-memory value match what actually gets stored, instead of only
    redacting a value that then gets re-shaped by the ORM after the fact.
    `set` has no defined iteration order, so its elements are sorted (by
    their string form, since set members here are always JSON-compatible
    scalars) before redaction to keep output deterministic.
    """
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, tuple):
        return [_redact_value(item) for item in value]
    if isinstance(value, set):
        return [_redact_value(item) for item in sorted(value, key=str)]
    if isinstance(value, dict):
        return {key: _redact_value(item) for key, item in value.items()}
    return value


class AuditLogger:
    def __init__(self, repository: JobRepository) -> None:
        self.repository = repository

    def record(self, event_type: EventType, job_lead_id: str | None = None, **payload: Any) -> None:
        self.repository.add_audit(
            AuditEvent(
                event_type=event_type.value,
                job_lead_id=job_lead_id,
                payload={key: _redact_value(value) for key, value in payload.items()},
            )
        )
