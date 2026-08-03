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
    """Recurse through dicts/lists redacting string leaves; every other
    type (int, float, bool, None, ...) is returned unchanged so payload
    data the user needs to read back later survives intact."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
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
