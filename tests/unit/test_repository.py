from unittest.mock import patch

import pytest
from sqlmodel import select

from app.config.settings import Settings
from app.domain.enums import ApplicationStatus
from app.tracker.db import create_engine_for, init_db, session_scope
from app.tracker.models import AuditEvent, JobLead, SchemaVersion
from app.tracker.repository import JobRepository


@pytest.fixture
def repo(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        yield JobRepository(session)


def make_lead(**overrides) -> JobLead:
    defaults = dict(
        source="manual", role_title="AI QA Engineer", company="Acme",
        description_raw="raw", description_clean="clean",
        status=ApplicationStatus.NEW, fit_score=88, fit_grade="A",
    )
    defaults.update(overrides)
    return JobLead(**defaults)


def test_add_assigns_id_and_persists(repo):
    saved = repo.add(make_lead())
    assert saved.id
    assert repo.get(saved.id) is not None


def test_list_filters_by_status(repo):
    repo.add(make_lead(status=ApplicationStatus.APPLY_NOW))
    repo.add(make_lead(status=ApplicationStatus.SKIP))
    assert len(repo.list(status=ApplicationStatus.APPLY_NOW)) == 1


def test_list_filters_by_grade(repo):
    repo.add(make_lead(fit_grade="A"))
    repo.add(make_lead(fit_grade="D"))
    assert len(repo.list(grade="A")) == 1


def test_json_columns_round_trip(repo):
    saved = repo.add(make_lead(red_flags=["one", "two"], matched_keywords=["playwright"]))
    fetched = repo.get(saved.id)
    assert fetched is not None
    assert fetched.red_flags == ["one", "two"]
    assert fetched.matched_keywords == ["playwright"]


def test_score_breakdown_survives_round_trip(repo):
    breakdown = [{"name": "work_type", "awarded": 20, "possible": 20, "reason": "W2 contract"}]
    saved = repo.add(make_lead(score_breakdown=breakdown))
    fetched = repo.get(saved.id)
    assert fetched is not None
    assert fetched.score_breakdown[0]["awarded"] == 20


def test_find_duplicate_matches_on_company_role_and_url(repo):
    repo.add(make_lead(source_url="https://example.com/job/1"))
    found = repo.find_duplicate("Acme", "AI QA Engineer", "https://example.com/job/1")
    assert found is not None


def test_find_duplicate_returns_none_for_new_job(repo):
    repo.add(make_lead())
    assert repo.find_duplicate("Other Co", "Different Role", None) is None


# --- Additional coverage: dedupe on all-None fields, JSON persistence across a
# fresh session (not the identity map), transaction-boundary/audit durability,
# and create_engine_for's handling of in-memory and non-sqlite URLs. See the
# task-12 report for the reasoning behind each of these. ---


def test_find_duplicate_returns_none_when_all_three_fields_are_none(repo):
    """An unparsed job (company/role_title/source_url all None -- the common
    case straight out of `parse_job`, which never fills in `company`) must
    never be reported as a duplicate of another all-None row. SQLAlchemy
    compiles `column == None` to `IS NULL`, so a naive query would match
    every row with all three columns NULL, collapsing distinct postings
    into one record. `find_duplicate` must refuse to call this a match.
    """
    repo.add(make_lead(company=None, role_title=None, source_url=None))
    assert repo.find_duplicate(None, None, None) is None


def test_find_duplicate_does_not_collapse_two_distinct_all_none_jobs(repo):
    """Two genuinely different postings that both happen to have
    company/role_title/source_url all None (e.g. two manually pasted job
    descriptions with no URL) must both survive as separate rows -- a
    dedupe check run before inserting the second one must not treat the
    first as a match.
    """
    first = repo.add(
        make_lead(company=None, role_title=None, source_url=None, description_raw="job one")
    )
    assert repo.find_duplicate(None, None, None) is None
    second = repo.add(
        make_lead(company=None, role_title=None, source_url=None, description_raw="job two")
    )
    assert first.id != second.id
    assert len(repo.list()) == 2


def test_json_columns_persist_across_a_fresh_session(settings):
    """Fetch through a brand-new `Session` (empty identity map) so the
    assertions genuinely exercise the JSON column's round trip through
    SQLite, rather than returning the same in-memory Python object the
    test just constructed.
    """
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        saved = JobRepository(session).add(
            make_lead(
                red_flags=["a", "b"],
                matched_keywords=["playwright"],
                score_breakdown=[{"name": "x", "awarded": 1, "possible": 2, "reason": "r"}],
            )
        )
        saved_id = saved.id

    with session_scope(engine) as session:
        fetched = session.get(JobLead, saved_id)
        assert fetched is not None
        assert fetched is not saved
        assert fetched.red_flags == ["a", "b"]
        assert fetched.matched_keywords == ["playwright"]
        expected_breakdown = [{"name": "x", "awarded": 1, "possible": 2, "reason": "r"}]
        assert fetched.score_breakdown == expected_breakdown


def test_audit_event_survives_a_later_failure_in_the_same_session_scope(settings):
    """`add_audit` commits immediately, independent of `session_scope`'s
    own commit-on-exit/rollback-on-exception. That is deliberate: an audit
    record written before a later statement in the same `with
    session_scope(...)` block raises must remain durable -- the audit log
    is supposed to be an honest record of what happened, including partial
    failures, not something that vanishes because something else in the
    same block later went wrong.
    """
    engine = create_engine_for(settings)
    init_db(engine)
    event = AuditEvent(event_type="status_change", payload={"from": "new", "to": "applied"})
    audit_id = event.id

    with pytest.raises(RuntimeError), session_scope(engine) as session:
        JobRepository(session).add_audit(event)
        raise RuntimeError("simulated failure after the audit was already committed")

    with session_scope(engine) as session:
        found = session.get(AuditEvent, audit_id)
        assert found is not None
        assert found.event_type == "status_change"
        assert found.payload == {"from": "new", "to": "applied"}


def test_create_engine_for_in_memory_sqlite_does_not_raise():
    settings = Settings(_env_file=None, database_url="sqlite:///:memory:")
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        assert session.exec(select(SchemaVersion)).first() is not None


def test_create_engine_for_skips_path_creation_for_non_sqlite_url():
    settings = Settings(
        _env_file=None, database_url="postgresql://user:pass@localhost/db"
    )
    with (
        patch("app.tracker.migrations.Path.mkdir") as mock_mkdir,
        patch("app.tracker.db.create_engine") as mock_create_engine,
    ):
        create_engine_for(settings)
    mock_mkdir.assert_not_called()
    mock_create_engine.assert_called_once_with(
        "postgresql://user:pass@localhost/db", echo=False
    )
