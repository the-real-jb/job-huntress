"""Single transactional workflow for recruiter status changes."""

from collections.abc import Callable
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.domain.enums import ApplicationStatus
from app.domain.events import status_changed_event
from app.services.event_rows import outbox_row
from app.services.job_query_service import JobNotFound
from app.services.scan_sources import utc_now
from app.tracker.models import AuditEvent
from app.tracker.status_manager import transition
from app.tracker.uow import UnitOfWorkFactory


class StatusChangeResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    job_id: str
    previous: ApplicationStatus
    current: ApplicationStatus


class JobWorkflowService:
    """Change state and persist its audit/outbox records as one transaction."""

    def __init__(
        self, uow_factory: UnitOfWorkFactory, clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    def change_status(self, job_id: str, target: ApplicationStatus) -> StatusChangeResult:
        with self._uow_factory() as uow:
            lead = uow.postings.get_lead(job_id)
            if lead is None:
                raise JobNotFound(job_id)
            previous = lead.status
            transition(lead, target)
            uow.postings.save_lead(lead)
            uow.events.add_audit(AuditEvent(
                event_type="status_changed",
                job_lead_id=lead.id,
                payload={"from": previous.value, "to": target.value},
            ))
            link = uow.postings.get_link_by_lead(lead.id)
            uow.events.add_outbox(outbox_row(status_changed_event(
                job_id=lead.id,
                posting_id=link.source_posting_id if link is not None else None,
                previous=previous.value,
                current=target.value,
                now=self._clock(),
            )))
            uow.commit()
        return StatusChangeResult(job_id=lead.id, previous=previous, current=target)
