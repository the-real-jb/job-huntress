"""Integration tests for `app.services.scan_inbox.scan_inbox`.

These exercise the full "many alert emails -> postings -> dedupe ->
score-or-stub -> persist" loop against a temp SQLite DB with
`NullProvider`, the same style `tests/integration/test_services.py` uses
for the single-posting import loop. Nothing here opens a socket: the
mailbox is a small in-memory `FakeMailSource` built from the same
`tests/fixtures/emails/*.eml` files `test_email_alerts.py` parses, and the
posting-page fetch is an injected fake, never the real
`app.ingest.job_url_parser.import_from_url`.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from app.domain.job import RawSource
from app.ingest.email_alerts import RawMailMessage
from app.ingest.job_url_parser import FetchBlocked
from app.llm.provider import NullProvider
from app.scoring.scoring_rules import load_rules
from app.services.scan_inbox import scan_inbox
from app.tracker.db import create_engine_for, init_db, session_scope
from app.tracker.repository import JobRepository

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "emails"
RULES = load_rules()

FULL_POSTING = """AI Quality Engineer
Acme AI - Remote (US)
W2 contract. Rate: $80/hr
LLM evaluation, RAG validation, hallucination testing, prompt regression suites.
Playwright, API testing, CI/CD, observability. Fintech client in a SOC 2 environment.
"""


def _message(name: str, uid: int) -> RawMailMessage:
    return RawMailMessage(uid=uid, raw=(FIXTURES / name).read_bytes())


@dataclass
class FakeMailSource:
    """A `MailSource` over a fixed, in-memory list of messages.

    Mirrors the real UID-filtering contract (`fetch_since` only returns
    messages with `uid > since_uid`) so dedupe/re-scan tests exercise the
    same behavior a real IMAP server would produce, without a socket.
    """

    messages: list[RawMailMessage] = field(default_factory=list)

    def fetch_since(
        self, folder: str, since_uid: int, since_date: date, limit: int | None
    ) -> list[RawMailMessage]:
        selected = sorted((m for m in self.messages if m.uid > since_uid), key=lambda m: m.uid)
        return selected[:limit] if limit is not None else selected


def _always_blocked(url: str) -> RawSource:
    raise FetchBlocked(f"blocked: {url}")


def _fetch_full_posting(url: str) -> RawSource:
    return RawSource(source="manual", source_url=url, raw_text=FULL_POSTING)


def _scan(
    mail_source, repo, *, dry_run: bool = False, limit: int | None = None, fetch_posting=None
):
    return scan_inbox(
        mail_source,
        repo,
        NullProvider(),
        RULES,
        imap_host="imap.example.com",
        imap_user="candidate@example.com",
        folder="INBOX",
        since=date.today() - timedelta(days=7),
        limit=limit,
        dry_run=dry_run,
        fetch_posting=fetch_posting,
    )


def test_scores_a_posting_when_the_page_fetch_succeeds(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)
        mail_source = FakeMailSource([_message("linkedin_single_job.eml", uid=1)])

        summary = _scan(mail_source, repo, fetch_posting=_fetch_full_posting)

        assert summary.messages_scanned == 1
        assert summary.postings_found == 1
        assert len(summary.scored) == 1
        assert summary.stubs == []
        lead = summary.scored[0]
        assert lead.fit_score is not None
        assert lead.fit_grade is not None
        assert repo.get(lead.id) is not None


def test_stores_a_scoreless_stub_when_the_page_fetch_is_blocked(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)
        mail_source = FakeMailSource([_message("linkedin_single_job.eml", uid=1)])

        summary = _scan(mail_source, repo, fetch_posting=_always_blocked)

        assert len(summary.stubs) == 1
        assert summary.scored == []
        stub = summary.stubs[0]
        assert stub.fit_score is None
        assert stub.fit_grade is None
        assert stub.role_title == "LLM Evaluation Consultant"
        assert stub.company == "Acme"
        assert stub.description_raw == ""
        assert stub.status.value == "new"
        # Persisted for real (not a dry run) -- must be readable back.
        assert repo.get(stub.id) is not None


def test_dry_run_reports_without_writing_anything(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)
        mail_source = FakeMailSource(
            [_message("linkedin_digest.eml", uid=1)]  # 3 postings, all blocked below
        )

        summary = _scan(mail_source, repo, dry_run=True, fetch_posting=_always_blocked)

        assert len(summary.stubs) == 3
        assert repo.list() == []
        assert repo.get_scan_state("imap.example.com", "candidate@example.com", "INBOX") is None


def test_rescanning_the_same_folder_twice_finds_no_new_messages(settings):
    """The literal spec requirement: re-scanning with nothing new in the
    mailbox produces zero new leads the second time. UID tracking means
    the second scan does not even re-fetch the message.
    """
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)
        mail_source = FakeMailSource([_message("linkedin_single_job.eml", uid=1)])

        first = _scan(mail_source, repo, fetch_posting=_always_blocked)
        assert len(first.stubs) == 1

        second = _scan(mail_source, repo, fetch_posting=_always_blocked)
        assert second.messages_scanned == 0
        assert second.postings_found == 0
        assert second.stubs == []
        assert second.scored == []


def test_the_same_posting_re_sent_in_a_new_digest_is_deduped_by_url(settings):
    """The scenario the spec calls out by name: a daily digest re-sends
    the same roles for days. A *different* message (new UID) carrying the
    same job URLs must not create duplicate leads.
    """
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)

        first_scan = FakeMailSource([_message("linkedin_digest.eml", uid=1)])
        first = _scan(first_scan, repo, fetch_posting=_always_blocked)
        assert len(first.stubs) == 3

        second_scan = FakeMailSource(
            [
                _message("linkedin_digest.eml", uid=1),
                _message("linkedin_digest_resend.eml", uid=2),
            ]
        )
        second = _scan(second_scan, repo, fetch_posting=_always_blocked)

        assert second.postings_found == 3
        assert second.already_tracked == 3
        assert second.scored == []
        assert second.stubs == []
        assert len(repo.list()) == 3


def test_a_tracking_url_resolves_to_the_real_posting_url_for_a_scored_lead(settings):
    """`fetch_posting` stands in for `import_from_url`, which follows an
    HTTP redirect and reports the *final* URL as `RawSource.source_url`.
    A scored lead must be stored under that final URL, not the alert's
    original tracking-wrapper link.
    """
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)
        mail_source = FakeMailSource([_message("indeed_alert.eml", uid=1)])
        final_url = "https://boards.greenhouse.io/acme/jobs/999"

        def _fetch_and_redirect(url: str) -> RawSource:
            assert "indeed.com/rc/clk" in url  # the alert's original tracking link
            return RawSource(source="greenhouse", source_url=final_url, raw_text=FULL_POSTING)

        summary = _scan(mail_source, repo, fetch_posting=_fetch_and_redirect)

        assert len(summary.scored) == 1
        lead = summary.scored[0]
        assert lead.source_url == final_url
        assert lead.source == "greenhouse"


def test_limit_caps_the_number_of_messages_fetched(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)
        mail_source = FakeMailSource(
            [
                _message("linkedin_single_job.eml", uid=1),
                _message("indeed_alert.eml", uid=2),
                _message("dice_alert.eml", uid=3),
            ]
        )

        summary = _scan(mail_source, repo, limit=1, fetch_posting=_always_blocked)

        assert summary.messages_scanned == 1


def test_a_posting_with_no_url_becomes_a_stub_without_fetching(settings, monkeypatch):
    """A posting `parse_alert_email` could not attach a URL to (rare, but
    the `AlertPosting.url` field is optional) must still land as a stub,
    and must never even attempt a page fetch -- there is nothing to fetch.
    """
    from app.domain.job import AlertPosting
    from app.services import scan_inbox as scan_inbox_module

    def _fake_parse(_raw: bytes) -> list[AlertPosting]:
        return [
            AlertPosting(
                title="Mystery Role", company=None, location=None, url=None, source="generic"
            )
        ]

    monkeypatch.setattr(scan_inbox_module, "parse_alert_email", _fake_parse)

    def _must_not_be_called(url: str) -> RawSource:
        raise AssertionError("fetch_posting must not be called for a URL-less posting")

    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)
        mail_source = FakeMailSource([_message("linkedin_single_job.eml", uid=1)])

        summary = _scan(mail_source, repo, fetch_posting=_must_not_be_called)

        assert len(summary.stubs) == 1
        assert summary.stubs[0].role_title == "Mystery Role"
        assert summary.stubs[0].fit_score is None
