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
    """`parse_job` never attempts company extraction. There is no reliable

    rules-based signal for it, and guessing would produce worse data than a
    null. A note must always be present so downstream consumers (e.g. a
    later red-flag check) can distinguish "never attempted" from "attempted
    and failed" -- structurally, via `attempted=False`, not by reading the
    free-text `reason`.
    """
    job = parse_job(RawSource(source="manual", raw_text=POSTING), load_rules())
    assert job.company is None
    company_notes = [note for note in job.extraction_notes if note.field == "company"]
    assert len(company_notes) == 1
    assert company_notes[0].attempted is False


def test_attempted_defaults_to_true_for_fields_that_were_looked_for():
    """`location`, `compensation`, and `role_title` reflect a genuine lookup

    that came up empty, so their notes must carry `attempted=True` (the
    `ExtractionNote` default) -- structurally distinct from `company`'s
    `attempted=False`.
    """
    job = parse_job(RawSource(source="manual", raw_text=""), load_rules())
    looked_for = {"location", "compensation", "role_title"}
    for note in job.extraction_notes:
        if note.field in looked_for:
            assert note.attempted is True
        elif note.field == "company":
            assert note.attempted is False


def test_company_note_present_even_when_everything_else_is_found():
    """The company note fires unconditionally. It is not gated on any

    other field being missing, since it reflects a design decision (never
    extract company), not an extraction failure.
    """
    job = parse_job(RawSource(source="manual", raw_text=POSTING), load_rules())
    assert any(note.field == "company" for note in job.extraction_notes)


def test_description_raw_preserved_byte_for_byte():
    """`description_raw` must be untouched, since downstream re-parses from

    it, while `description_clean` is the normalized form. Confirmed with
    input that has runs of internal whitespace and multiple blank lines,
    which `_clean` collapses.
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

    It skips a small, bounded set of known call-to-action/navigation lines
    (e.g. "Apply Now") and otherwise takes the first non-blank line
    verbatim as `role_title`. These tests pin its documented, honest
    behavior, including the one case it deliberately does not try to fix:
    a leading company banner line, which -- unlike a CTA phrase -- is drawn
    from an unbounded vocabulary with no reliable rules-based signal to
    detect.
    """

    def test_skips_leading_blank_lines_and_whitespace(self):
        text = "   \n\n  \nQA Engineer\nMore details.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.role_title == "QA Engineer"

    def test_takes_a_leading_company_banner_line_literally(self):
        """A posting scraped with a company banner ahead of the title

        produces a role_title that is actually the company name. This is a
        known, accepted limitation: there is no reliable rules-based way to
        distinguish a banner line from a real one-line title, since company
        names are an unbounded vocabulary, and this module deliberately
        does not guess (mirroring the `company` field's design). The LLM
        enhancement layer is the intended place to correct this, not the
        rules engine.
        """
        text = "Acme Analytics\nSenior QA Engineer\nHybrid role in Charlotte.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.role_title == "Acme Analytics"

    def test_skips_a_leading_apply_now_line_and_uses_the_next_line(self):
        """Unlike a company banner, "Apply Now" is a small, bounded,

        enumerable phrase (like the work-arrangement denylist in
        `location_parser`), so it is skipped rather than taken literally.
        """
        text = "Apply Now\nSenior QA Engineer\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.role_title == "Senior QA Engineer"

    def test_cta_match_is_case_insensitive_and_whitespace_tolerant(self):
        text = "  APPLY NOW  \nQA Engineer\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.role_title == "QA Engineer"

    def test_a_real_title_beginning_with_apply_survives_intact(self):
        """The CTA filter matches the entire stripped line, not a substring

        or prefix, so a genuine title that happens to start with the word
        "Apply" is not discarded.
        """
        text = "Apply Platform Engineer\nBuild internal tooling.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.role_title == "Apply Platform Engineer"

    def test_labelled_first_line_yields_the_bare_title(self):
        """Every fixture's first line is "Role: <title>", scraped straight
        from a labelled field. `role_title` must be the bare title, not the
        literal "Role: " prefix -- that prefix otherwise leaks into prose,
        the packet H1, `list` output, and the export filename.
        """
        text = "Role: AI QA Engineer\nMore details.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.role_title == "AI QA Engineer"

    def test_unlabelled_first_line_is_unchanged(self):
        text = "AI QA Engineer\nMore details.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.role_title == "AI QA Engineer"

    def test_title_merely_containing_a_colon_is_not_mangled(self):
        """The label strip is anchored to the start of the line, so a title
        that isn't one of the known label words but happens to contain a
        colon later on survives intact.
        """
        text = "Engineer: Platform\nMore details.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.role_title == "Engineer: Platform"

    def test_other_label_words_are_also_stripped(self):
        for label in ("Job Title", "Position", "Title"):
            text = f"{label}: Senior QA Engineer\nMore details.\n"
            job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
            assert job.role_title == "Senior QA Engineer"

    def test_falls_back_to_first_line_when_every_line_is_a_cta_phrase(self):
        """If every non-blank line matches the CTA denylist, `_first_line`

        falls back to the first non-blank line rather than reporting no
        title at all -- only genuinely empty/whitespace-only input returns
        None (and gets the `role_title` note).
        """
        text = "Apply Now\nShare this job\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.role_title == "Apply Now"
        noted = {note.field for note in job.extraction_notes}
        assert "role_title" not in noted
