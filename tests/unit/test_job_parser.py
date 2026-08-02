from app.domain.enums import ContractType, RemoteStatus
from app.domain.job import RawSource
from app.parsing.job_parser import parse_job
from app.scoring.scoring_rules import load_rules

POSTING = """AI Quality Engineer
Acme Analytics - Charlotte, NC
Hybrid - 2 days onsite. W2 contract, 12 months.
Rate: $70/hr
You will build Playwright automation and evaluate RAG pipelines for a fintech client.
"""


def test_parses_all_fields_from_a_realistic_posting():
    job = parse_job(RawSource(source="manual", raw_text=POSTING), load_rules())
    assert job.location == "Charlotte, NC"
    assert job.remote_status is RemoteStatus.HYBRID
    assert job.contract_type is ContractType.CONTRACT_TO_HIRE or (
        job.contract_type is ContractType.W2_CONTRACT
    )
    assert job.compensation.min_hourly == 70.0
    assert "playwright" in job.matched_skills["qa_sdet"]
    assert job.description_raw == POSTING


def test_records_extraction_notes_for_missing_fields():
    job = parse_job(RawSource(source="manual", raw_text="Nothing useful."), load_rules())
    noted = {note.field for note in job.extraction_notes}
    assert "location" in noted
    assert "compensation" in noted


def test_role_title_defaults_to_first_nonempty_line():
    job = parse_job(RawSource(source="manual", raw_text=POSTING), load_rules())
    assert job.role_title == "AI Quality Engineer"


def test_company_is_never_extracted_and_always_noted():
    """`parse_job` never attempts company extraction -- there is no reliable

    rules-based signal for it, and guessing would produce worse data than a
    null. A note must always be present so downstream consumers (e.g. a
    later red-flag check) can distinguish "never attempted" from "attempted
    and failed", and must not raise a false red flag on every single job.
    """
    job = parse_job(RawSource(source="manual", raw_text=POSTING), load_rules())
    assert job.company is None
    company_notes = [note for note in job.extraction_notes if note.field == "company"]
    assert len(company_notes) == 1
    reason = company_notes[0].reason.lower()
    # The reason must read as "never attempted", not "attempted and failed".
    assert "not attempt" in reason or "never attempt" in reason


def test_company_note_present_even_when_everything_else_is_found():
    """The company note fires unconditionally -- it is not gated on any

    other field being missing, since it reflects a design decision (never
    extract company), not an extraction failure.
    """
    job = parse_job(RawSource(source="manual", raw_text=POSTING), load_rules())
    assert any(note.field == "company" for note in job.extraction_notes)


def test_description_raw_preserved_byte_for_byte():
    """`description_raw` must be untouched -- downstream re-parses from it --

    while `description_clean` is the normalized form. Confirmed with input
    that has runs of internal whitespace and multiple blank lines, which
    `_clean` collapses.
    """
    messy = "Title\t\t Here\n\n\n\nBody   text  with    spaces.\n\n\n"
    job = parse_job(RawSource(source="manual", raw_text=messy), load_rules())
    assert job.description_raw == messy
    assert job.description_clean != messy
    assert "\n\n\n" not in job.description_clean
    assert "   " not in job.description_clean


class TestHostileInput:
    """Nothing may raise on a malformed or empty posting."""

    def test_empty_string_does_not_raise(self):
        job = parse_job(RawSource(source="manual", raw_text=""), load_rules())
        assert job.role_title is None
        assert job.company is None
        assert job.location is None
        assert job.description_raw == ""
        assert job.description_clean == ""
        noted = {note.field for note in job.extraction_notes}
        assert {"location", "compensation", "role_title", "company"} <= noted

    def test_whitespace_only_does_not_raise(self):
        job = parse_job(RawSource(source="manual", raw_text="   \n\t\n   "), load_rules())
        assert job.role_title is None
        assert job.description_clean == ""
        noted = {note.field for note in job.extraction_notes}
        assert "role_title" in noted

    def test_single_word_does_not_raise(self):
        job = parse_job(RawSource(source="manual", raw_text="Engineer"), load_rules())
        assert job.role_title == "Engineer"
        assert job.location is None
        assert job.compensation.text is None


class TestRoleTitleFirstLineHeuristic:
    """`_first_line` is a best-effort heuristic, not a semantic guarantee.

    It takes the first non-blank line verbatim as `role_title`. These tests
    pin its documented, honest behavior -- including the cases where it is
    known to produce a wrong-looking result (a company banner or an "Apply
    now" CTA line ahead of the real title) -- rather than silently guessing
    at a fix that itself has no reliable signal to work from.
    """

    def test_skips_leading_blank_lines_and_whitespace(self):
        text = "   \n\n  \nQA Engineer\nMore details.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.role_title == "QA Engineer"

    def test_takes_a_leading_company_banner_line_literally(self):
        """A posting scraped with a company banner ahead of the title

        produces a role_title that is actually the company name. This is a
        known, accepted limitation -- there is no reliable rules-based way
        to distinguish a banner line from a real one-line title, and this
        module deliberately does not guess (mirroring the `company` field's
        design). The LLM enhancement layer is the intended place to correct
        this, not the rules engine.
        """
        text = "Acme Analytics\nSenior QA Engineer\nHybrid role in Charlotte.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.role_title == "Acme Analytics"

    def test_takes_a_leading_apply_now_line_literally(self):
        text = "Apply Now\nSenior QA Engineer\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.role_title == "Apply Now"
