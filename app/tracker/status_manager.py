"""Application-status transition guard and business-day follow-up math.

`can_transition` layers two rules on top of an explicit adjacency map
(`_ALLOWED`): terminal statuses (`REJECTED`, `CLOSED`, `SKIP`) can never
transition out, and any non-terminal status may transition directly to a
terminal one (an applicant can bail out or get rejected from anywhere in
the pipeline). Neither rule special-cases the diagonal, so `can_transition
(x, x)` falls through to the map lookup for non-terminal `x` -- and since
no status lists itself as its own successor, every self-transition is
rejected. That is intentional: a "transition" implies a state change, so
recording a move from a status to itself would be a no-op audit entry
Task 14 has no reason to log.

Holidays are explicitly out of scope; `business_days_after` only skips
Saturdays and Sundays.
"""

from datetime import date, timedelta

from app.domain.enums import ApplicationStatus
from app.tracker.models import JobLead

FOLLOW_UP_BUSINESS_DAYS = 5

_TERMINAL = {ApplicationStatus.REJECTED, ApplicationStatus.CLOSED, ApplicationStatus.SKIP}

_ALLOWED: dict[ApplicationStatus, set[ApplicationStatus]] = {
    ApplicationStatus.NEW: {ApplicationStatus.REVIEWED, ApplicationStatus.APPLY_NOW},
    ApplicationStatus.REVIEWED: {ApplicationStatus.APPLY_NOW, ApplicationStatus.DRAFTED},
    ApplicationStatus.APPLY_NOW: {ApplicationStatus.DRAFTED},
    ApplicationStatus.DRAFTED: {ApplicationStatus.APPLIED},
    ApplicationStatus.APPLIED: {ApplicationStatus.FOLLOW_UP_DUE, ApplicationStatus.INTERVIEWING},
    ApplicationStatus.FOLLOW_UP_DUE: {ApplicationStatus.INTERVIEWING},
    ApplicationStatus.INTERVIEWING: set(),
    ApplicationStatus.REJECTED: set(),
    ApplicationStatus.CLOSED: set(),
    ApplicationStatus.SKIP: set(),
}


class InvalidTransition(Exception):
    pass


def business_days_after(start: date, days: int) -> date:
    """Return the date `days` business days after `start`.

    `start` itself is never counted, even if it falls on a weekend --
    the loop always advances at least one day before checking. `days=0`
    returns `start` unchanged regardless of what day of the week it is.
    """
    current = start
    remaining = days
    while remaining > 0:
        current += timedelta(days=1)
        if current.weekday() < 5:
            remaining -= 1
    return current


def follow_up_date_for(applied_on: date) -> date:
    return business_days_after(applied_on, FOLLOW_UP_BUSINESS_DAYS)


def can_transition(current: ApplicationStatus, target: ApplicationStatus) -> bool:
    if current in _TERMINAL:
        return False
    if target in _TERMINAL:
        return True
    return target in _ALLOWED[current]


def transition(lead: JobLead, target: ApplicationStatus, today: date | None = None) -> JobLead:
    """Move `lead` to `target`, mutating and returning it.

    Validation happens before any mutation: if the transition is not
    allowed, `InvalidTransition` is raised and `lead` is left exactly as
    it was passed in -- safe for a caller to catch and retry or discard
    without needing to roll back partial state.
    """
    if not can_transition(lead.status, target):
        raise InvalidTransition(f"Cannot move from {lead.status.value} to {target.value}")

    lead.status = target
    if target is ApplicationStatus.APPLIED:
        applied_on = today or date.today()
        lead.date_applied = applied_on
        lead.follow_up_date = follow_up_date_for(applied_on)
    return lead
