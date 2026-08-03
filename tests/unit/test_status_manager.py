from datetime import date

import pytest

from app.domain.enums import ApplicationStatus
from app.tracker.models import JobLead
from app.tracker.status_manager import (
    InvalidTransition,
    business_days_after,
    can_transition,
    transition,
)


def make_lead(status: ApplicationStatus) -> JobLead:
    return JobLead(source="manual", description_raw="r", description_clean="c", status=status)


def test_allows_forward_transitions():
    assert can_transition(ApplicationStatus.NEW, ApplicationStatus.REVIEWED)
    assert can_transition(ApplicationStatus.DRAFTED, ApplicationStatus.APPLIED)


def test_rejects_nonsense_transitions():
    assert not can_transition(ApplicationStatus.REJECTED, ApplicationStatus.NEW)
    assert not can_transition(ApplicationStatus.NEW, ApplicationStatus.INTERVIEWING)


def test_transition_raises_on_invalid():
    lead = make_lead(ApplicationStatus.REJECTED)
    with pytest.raises(InvalidTransition):
        transition(lead, ApplicationStatus.NEW)


def test_applying_sets_date_applied_and_follow_up():
    lead = make_lead(ApplicationStatus.DRAFTED)
    updated = transition(lead, ApplicationStatus.APPLIED, today=date(2026, 8, 3))
    assert updated.date_applied == date(2026, 8, 3)
    assert updated.follow_up_date == date(2026, 8, 10)


def test_business_days_skips_weekends():
    # Monday 2026-08-03 + 5 business days = Monday 2026-08-10
    assert business_days_after(date(2026, 8, 3), 5) == date(2026, 8, 10)
    # Friday 2026-08-07 + 1 business day = Monday 2026-08-10
    assert business_days_after(date(2026, 8, 7), 1) == date(2026, 8, 10)


def test_skip_is_reachable_from_any_open_status():
    for status in (ApplicationStatus.NEW, ApplicationStatus.REVIEWED, ApplicationStatus.APPLY_NOW):
        assert can_transition(status, ApplicationStatus.SKIP)


# --- Edge cases worth pinning beyond the brief's floor ---


def test_terminal_statuses_never_transition_out():
    for terminal in (ApplicationStatus.REJECTED, ApplicationStatus.CLOSED, ApplicationStatus.SKIP):
        for target in ApplicationStatus:
            assert not can_transition(terminal, target)


def test_self_transition_is_never_allowed():
    # A "transition" implies a state change; every status (terminal or not)
    # should reject transitioning to itself.
    for status in ApplicationStatus:
        assert not can_transition(status, status)


def test_any_non_terminal_status_can_reach_any_terminal_status():
    non_terminal = (
        ApplicationStatus.NEW,
        ApplicationStatus.REVIEWED,
        ApplicationStatus.APPLY_NOW,
        ApplicationStatus.DRAFTED,
        ApplicationStatus.APPLIED,
        ApplicationStatus.FOLLOW_UP_DUE,
        ApplicationStatus.INTERVIEWING,
    )
    terminal = (ApplicationStatus.REJECTED, ApplicationStatus.CLOSED, ApplicationStatus.SKIP)
    for status in non_terminal:
        for target in terminal:
            assert can_transition(status, target)


def test_rejected_transition_leaves_lead_completely_untouched():
    lead = make_lead(ApplicationStatus.REJECTED)
    lead.date_applied = date(2026, 1, 1)
    lead.follow_up_date = date(2026, 1, 8)
    lead.notes = "original notes"
    with pytest.raises(InvalidTransition):
        transition(lead, ApplicationStatus.NEW)
    assert lead.status == ApplicationStatus.REJECTED
    assert lead.date_applied == date(2026, 1, 1)
    assert lead.follow_up_date == date(2026, 1, 8)
    assert lead.notes == "original notes"


def test_business_days_after_zero_days_returns_start_unchanged():
    assert business_days_after(date(2026, 8, 3), 0) == date(2026, 8, 3)
    # Even on a weekend start, 0 business days means no movement.
    assert business_days_after(date(2026, 8, 1), 0) == date(2026, 8, 1)


def test_business_days_after_weekend_start():
    # Saturday 2026-08-01 + 1 business day = Monday 2026-08-03
    assert business_days_after(date(2026, 8, 1), 1) == date(2026, 8, 3)
    # Sunday 2026-08-02 + 1 business day = Monday 2026-08-03
    assert business_days_after(date(2026, 8, 2), 1) == date(2026, 8, 3)


def test_transition_to_follow_up_due_does_not_clobber_date_applied():
    lead = make_lead(ApplicationStatus.APPLIED)
    lead.date_applied = date(2026, 8, 3)
    lead.follow_up_date = date(2026, 8, 10)
    updated = transition(lead, ApplicationStatus.FOLLOW_UP_DUE, today=date(2026, 8, 11))
    assert updated.date_applied == date(2026, 8, 3)
    assert updated.follow_up_date == date(2026, 8, 10)
