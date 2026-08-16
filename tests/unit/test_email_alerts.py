"""Pure-parser tests for `app.ingest.email_alerts.parse_alert_email`.

Every fixture here is a hand-built, anonymised `.eml` file under
`tests/fixtures/emails/` -- generated once with the stdlib `email` package
so the MIME structure (quoted-printable transfer encoding, RFC 2047
encoded headers, multipart boundaries) is genuinely valid, not hand-typed
and hoped-for. Nothing in this module opens a socket or reads a real
mailbox: `parse_alert_email` takes raw bytes in and returns
`AlertPosting`s out, exactly like `app.parsing.job_parser.parse_job` is
pure over posting text.
"""

from pathlib import Path

from app.ingest.email_alerts import parse_alert_email

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "emails"


def _load(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def test_linkedin_digest_extracts_all_three_jobs_from_html():
    postings = parse_alert_email(_load("linkedin_digest.eml"))

    assert len(postings) == 3
    assert all(p.source == "linkedin" for p in postings)
    titles = [p.title for p in postings]
    assert "Senior AI Quality Engineer" in titles
    assert "SDET, Payments" in titles
    assert "QA Automation Lead" in titles


def test_linkedin_digest_prefers_html_over_plain_text():
    """The plain-text alternative in this fixture deliberately lists only
    ONE job (different content than the HTML's three), so getting all
    three back proves the HTML part was used, not the plain-text one.
    """
    postings = parse_alert_email(_load("linkedin_digest.eml"))
    assert len(postings) == 3


def test_linkedin_digest_decodes_quoted_printable_and_encoded_subject():
    """The fixture's HTML body uses `Content-Transfer-Encoding:
    quoted-printable` and contains a literal em dash inside an encoded
    run (`=E2=80=94`); the `Subject` header is RFC 2047 encoded
    (`=?utf-8?b?...?=`). Neither should leak into parsed output as mangled
    text or block parsing outright.
    """
    postings = parse_alert_email(_load("linkedin_digest.eml"))
    company = next(p.company for p in postings if p.title == "Senior AI Quality Engineer")
    assert company == "Meridian Financial"


def test_linkedin_postings_carry_company_and_location():
    postings = parse_alert_email(_load("linkedin_digest.eml"))
    sdet = next(p for p in postings if p.title == "SDET, Payments")
    assert sdet.company == "Northwind"
    assert sdet.location == "Remote (US)"
    assert sdet.url == "https://www.linkedin.com/comm/jobs/view/4222222222/?trackingId=def456"


def test_linkedin_digest_does_not_yield_the_unsubscribe_link_as_a_posting():
    postings = parse_alert_email(_load("linkedin_digest.eml"))
    assert not any("unsubscribe" in (p.title or "").lower() for p in postings)


def test_indeed_alert_extracts_one_job():
    postings = parse_alert_email(_load("indeed_alert.eml"))

    assert len(postings) == 1
    posting = postings[0]
    assert posting.source == "indeed"
    assert posting.title == "LLM Evaluation Consultant"
    assert posting.company == "Acme AI"
    assert posting.location == "Remote"
    assert "indeed.com/rc/clk" in (posting.url or "")


def test_dice_alert_extracts_one_job_from_html():
    postings = parse_alert_email(_load("dice_alert.eml"))

    assert len(postings) == 1
    posting = postings[0]
    assert posting.source == "dice"
    assert posting.title == "Senior SDET"
    assert posting.company == "Vertex Systems"
    assert posting.location == "Charlotte, NC"


def test_dice_alert_falls_back_to_plain_text_when_there_is_no_html_part():
    postings = parse_alert_email(_load("dice_alert_plain_only.eml"))

    assert len(postings) == 1
    posting = postings[0]
    assert posting.source == "dice"
    assert posting.title == "QA Automation Engineer"
    assert posting.company == "Riverstone Labs"
    assert posting.location == "Remote"
    assert posting.url == "https://www.dice.com/job-detail/plain-only-job-id-0001"


def test_google_alert_extracts_title_and_resolves_wrapped_url():
    """The anchor's own text is the whole card squashed into one string --
    "Title - Company - Source" -- with "Greenhouse" recognized as noise
    because it is exactly the board label `normalize_source` derives from
    this same posting's (unwrapped) URL, not because "Greenhouse" is
    hardcoded anywhere as a company/board name.
    """
    postings = parse_alert_email(_load("google_alert.eml"))

    assert len(postings) == 1
    posting = postings[0]
    assert posting.source == "google_alerts"
    assert posting.title == "AI Governance Consultant"
    assert posting.company == "Meridian Financial"
    assert posting.url == "https://boards.greenhouse.io/meridian/jobs/56789"


def test_google_alert_never_fabricates_location():
    """Google Alerts gives a title and a free-text snippet, not a
    structured location field the way a job board's own digest does --
    guessing one out of nearby snippet text would present an invented
    value as if the alert had actually stated it. (Company is different:
    see `test_google_alert_extracts_title_and_resolves_wrapped_url` --
    when the anchor's own title text confidently states one, that is not
    a guess.)
    """
    postings = parse_alert_email(_load("google_alert.eml"))
    assert postings[0].location is None


def test_generic_fallback_extracts_a_job_like_link_from_an_unknown_sender():
    postings = parse_alert_email(_load("generic_alert.eml"))

    assert len(postings) == 1
    posting = postings[0]
    assert posting.source == "generic"
    assert posting.title == "Backend Platform Engineer"
    assert posting.company == "Fictional Robotics"
    assert posting.location == "Denver, CO"


def test_non_job_email_yields_zero_postings():
    """A shipping notification has no job-alert sender and no job-like
    href pattern in its links (a tracking link, an unsubscribe link) --
    it must yield nothing, not a garbage guess.
    """
    postings = parse_alert_email(_load("not_a_job_alert.eml"))
    assert postings == []


def test_malformed_bytes_do_not_raise():
    assert parse_alert_email(b"not a valid email message at all \x00\x01") == []
