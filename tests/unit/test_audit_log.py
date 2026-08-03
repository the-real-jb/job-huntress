from sqlmodel import select

from app.security.audit_log import AuditLogger, EventType
from app.tracker.db import create_engine_for, init_db, session_scope
from app.tracker.models import AuditEvent
from app.tracker.repository import JobRepository

# Note on structure: every assertion below runs *inside* the `with
# session_scope(...)` block, not after it. `session_scope` commits on exit,
# and SQLAlchemy's default `expire_on_commit=True` expires every loaded
# object's attributes on that commit; once the block has also closed the
# session, any attribute access on a previously-fetched row raises
# `DetachedInstanceError`. `tests/unit/test_repository.py` already follows
# this same in-block-assertion convention for exactly that reason (see e.g.
# `test_audit_event_survives_a_later_failure_in_the_same_session_scope`).


def test_records_event_with_payload(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        AuditLogger(JobRepository(session)).record(
            EventType.JOB_IMPORTED, job_lead_id="abc", source="manual"
        )
        events = session.exec(select(AuditEvent)).all()
        assert len(events) == 1
        assert events[0].event_type == "job_imported"
        assert events[0].payload["source"] == "manual"


def test_payload_is_redacted(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        AuditLogger(JobRepository(session)).record(
            EventType.MESSAGE_GENERATED, recruiter="jb@example.com"
        )
        event = session.exec(select(AuditEvent)).first()
        assert event is not None
        assert "jb@example.com" not in str(event.payload)


def test_all_eight_spec_events_exist():
    expected = {
        "job_imported",
        "job_scored",
        "packet_generated",
        "resume_variant_selected",
        "message_generated",
        "status_changed",
        "follow_up_due",
        "application_marked_submitted",
    }
    assert {e.value for e in EventType} == expected


def test_record_with_no_job_lead_id_and_no_payload(settings):
    # job_lead_id is optional and payload can be empty (e.g. a follow-up-due
    # sweep that isn't tied to a single lead being newly created). The event
    # must still be recorded -- the audit log must never silently drop an
    # event just because it's sparse.
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        AuditLogger(JobRepository(session)).record(EventType.FOLLOW_UP_DUE)
        event = session.exec(select(AuditEvent)).first()
        assert event is not None
        assert event.job_lead_id is None
        assert event.payload == {}


def test_nested_payload_is_redacted_and_non_strings_survive(settings):
    # _redact_value recurses through dicts/lists; ints, bools, and None must
    # pass through unchanged, and PII nested inside a list-of-dicts must
    # still be caught rather than only checking top-level string values.
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        AuditLogger(JobRepository(session)).record(
            EventType.PACKET_GENERATED,
            job_lead_id="abc",
            attempt=2,
            success=True,
            reviewer=None,
            contacts=[{"name": "Jane", "email": "jane@example.com"}],
        )
        event = session.exec(select(AuditEvent)).first()
        assert event is not None
        payload = event.payload
        assert payload["attempt"] == 2
        assert payload["success"] is True
        assert payload["reviewer"] is None
        assert "jane@example.com" not in str(payload)
        assert "[EMAIL]" in payload["contacts"][0]["email"]


def test_record_never_drops_an_event_even_with_ordinary_text_payload(settings):
    # Ordinary (non-PII) text in a payload must survive unredacted so the
    # audit trail stays truthful and useful later -- redaction must not
    # over-fire and destroy job data the user needs to read back.
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        AuditLogger(JobRepository(session)).record(
            EventType.JOB_SCORED,
            job_lead_id="abc",
            summary="Senior SDET with Playwright experience.",
        )
        event = session.exec(select(AuditEvent)).first()
        assert event is not None
        assert event.payload["summary"] == "Senior SDET with Playwright experience."
