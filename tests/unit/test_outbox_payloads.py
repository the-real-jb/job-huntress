from datetime import UTC, datetime

from app.domain.events import posting_observed_event, status_changed_event
from app.services.event_rows import outbox_row


def test_public_event_rows_allowlist_payloads() -> None:
    email = "candidate@example.test"
    phone = "+1-555-0100"
    note = "private recruiter note"
    token = "actual-secret-token"
    posting_text = "ordinary posting text"

    observed = outbox_row(
        posting_observed_event(
            posting_id="posting-1",
            snapshot_id="snapshot-1",
            snapshot_hash="hash-1",
            outcome="new",
            now=datetime(2026, 8, 16, tzinfo=UTC),
        )
    )
    changed = outbox_row(
        status_changed_event(
            job_id="job-1",
            posting_id="posting-1",
            previous="new",
            current="applied",
            now=datetime(2026, 8, 16, tzinfo=UTC),
        )
    )

    serialized = observed.model_dump_json() + changed.model_dump_json()
    for private_value in (email, phone, note, token, posting_text):
        assert private_value not in serialized
    assert observed.payload == {
        "occurred_at": "2026-08-16T00:00:00+00:00",
        "snapshot_id": "snapshot-1",
        "outcome": "new",
    }
