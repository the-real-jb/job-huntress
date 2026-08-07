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


def test_company_is_extracted_from_the_separator_form_on_line_two():
    """`POSTING`'s second line ("Acme Analytics - Charlotte, NC") is the
    `<Company> - <City>, <ST>` structured form `_extract_company` now
    trusts, verified by reusing `parse_location` on the remainder. No note
    is recorded, exactly like a `location`/`compensation`/`role_title`
    field that was successfully found.
    """
    job = parse_job(RawSource(source="manual", raw_text=POSTING), load_rules())
    assert job.company == "Acme Analytics"
    assert not any(note.field == "company" for note in job.extraction_notes)


def test_attempted_defaults_to_true_for_every_field_that_was_looked_for():
    """`location`, `compensation`, `role_title`, and now `company` all

    reflect a genuine lookup that came up empty on empty input, so their
    notes must all carry `attempted=True` (the `ExtractionNote` default).
    `company` no longer gets the structurally distinct `attempted=False`
    "never even looked" note that a bare, unstructured prose company name
    still correctly gets skipped for -- see the module docstring.
    """
    job = parse_job(RawSource(source="manual", raw_text=""), load_rules())
    looked_for = {"location", "compensation", "role_title", "company"}
    seen = set()
    for note in job.extraction_notes:
        if note.field in looked_for:
            assert note.attempted is True
            seen.add(note.field)
    assert seen == looked_for


def test_company_note_absent_when_a_company_is_actually_found():
    """Unlike the old "always None, always noted" design, a note is only

    recorded on genuine failure -- exactly the same convention as
    `location`, `compensation`, and `role_title`.
    """
    job = parse_job(RawSource(source="manual", raw_text=POSTING), load_rules())
    assert job.company is not None
    assert not any(note.field == "company" for note in job.extraction_notes)


def test_company_note_present_when_extraction_genuinely_fails():
    text = "Senior QA Engineer\nSome unstructured prose with no company signal.\n"
    job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
    assert job.company is None
    company_notes = [note for note in job.extraction_notes if note.field == "company"]
    assert len(company_notes) == 1
    assert company_notes[0].attempted is True


class TestCompanyExtraction:
    """Covers the two structured forms `_extract_company` trusts, the

    reject cases that must fall through rather than accept a wrong value,
    and the `None` fallback for unstructured prose.
    """

    def test_labelled_company_line(self):
        text = "Senior QA Engineer\nCompany: Acme Corp\nRemote. $70/hr.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company == "Acme Corp"

    def test_labelled_line_is_case_insensitive_and_accepts_synonyms(self):
        for label in ("company", "COMPANY", "Employer", "organization", "Organization"):
            text = f"Senior QA Engineer\n{label}: Acme Corp\nRemote. $70/hr.\n"
            job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
            assert job.company == "Acme Corp", label

    def test_separator_form_with_hyphen(self):
        text = "Senior QA Engineer\nAcme Corp - Charlotte, NC\nHybrid.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company == "Acme Corp"

    def test_separator_form_with_em_dash(self):
        text = "Senior QA Engineer\nAcme Corp — Charlotte, NC\nHybrid.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company == "Acme Corp"

    def test_separator_form_with_en_dash(self):
        text = "Senior QA Engineer\nAcme Corp – Charlotte, NC\nHybrid.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company == "Acme Corp"

    def test_separator_form_tolerates_trailing_content_after_the_location(self):
        text = "Senior QA Engineer\nAcme Corp - Charlotte, NC (Hybrid)\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company == "Acme Corp"

    def test_bare_unspaced_hyphen_is_not_treated_as_a_separator(self):
        """A hyphen with no surrounding spaces shows up constantly inside

        ordinary words/ranges ("end-to-end", "$70-90/hr") and must not be
        mistaken for the company/location separator.
        """
        text = "Senior QA Engineer\nEnd-to-end platform, Charlotte, NC\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company is None

    def test_rejects_a_candidate_that_is_the_role_title(self):
        """A separator match whose "before" half is exactly the role title

        (some boards repeat the title on a second, "Title - City, ST" line)
        is not a company line -- fall through to None rather than accept
        it.
        """
        text = "Senior QA Engineer\nSenior QA Engineer - Charlotte, NC\nMore details.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company is None

    def test_rejects_a_cta_line_as_a_labelled_company_value(self):
        text = "Company: Apply Now\nSenior QA Engineer\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company is None

    def test_rejects_a_candidate_that_is_itself_a_location(self):
        """If the text before the separator itself parses as a city/state,

        it is not a company name -- even though the text after the
        separator also happens to parse as one.
        """
        text = "Senior QA Engineer\nCharlotte, NC - Atlanta, GA\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company is None

    def test_falls_back_to_labelled_form_when_separator_form_would_misfire(self):
        """When both forms are present, the labelled line wins -- it is the

        stronger, unambiguous signal.
        """
        text = (
            "Senior QA Engineer\n"
            "Company: Acme Corp\n"
            "Some Other Line - Charlotte, NC\n"
        )
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company == "Acme Corp"

    def test_no_structured_signal_leaves_company_none(self):
        """A leading company-banner line with no label and no location

        pairing is exactly the unbounded-prose case this module
        deliberately does not guess at (mirrors `_first_line`'s documented
        limitation for the same input shape).
        """
        text = "Acme Analytics\nSenior QA Engineer\nHybrid role in Charlotte.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company is None

    def test_separator_form_with_remote_us_qualifier(self):
        """The most common remote posting shape -- `<Company> - Remote
        (US)` -- must resolve to the company, not `None`. Before this fix,
        `parse_location("Remote (US)")` correctly refuses to treat "Remote"
        as a city (see `location_parser`), which left this extremely
        common form entirely unhandled.
        """
        text = "Senior QA Engineer\nNorthwind Analytics - Remote (US)\nW2 contract.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company == "Northwind Analytics"

    def test_separator_form_with_bare_remote_and_em_dash(self):
        text = "Senior QA Engineer\nNorthwind Analytics — Remote\nW2 contract.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company == "Northwind Analytics"

    def test_separator_form_with_hybrid_and_a_comma_separated_city(self):
        """"Hybrid, Charlotte NC" has no comma before the state code, so
        `parse_location` alone does not match it -- this is exactly the
        work-mode-remainder path, not the location path, even though a
        location also happens to be present.
        """
        text = "Senior QA Engineer\nNorthwind Analytics - Hybrid, Charlotte NC\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company == "Northwind Analytics"

    def test_separator_form_with_onsite_and_hyphenated_variant(self):
        text = "Senior QA Engineer\nAcme Corp - On-site\nMore details.\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company == "Acme Corp"

    def test_work_mode_remainder_does_not_suppress_the_missing_company_flag_falsely(self):
        """A line that merely *mentions* remote/hybrid/onsite somewhere in
        the middle of an unrelated sentence -- not as the leading word of
        the remainder -- must not be mistaken for this structured field.
        """
        text = (
            "Senior QA Engineer\n"
            "Great Company - We occasionally allow remote work for senior staff\n"
        )
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        # "We occasionally..." does not open with a work-mode word, so this
        # must fall through to None rather than accept "Great Company".
        assert job.company is None

    def test_separator_form_is_only_scanned_on_early_lines(self):
        """The separator form is bounded to the posting's header block, not

        the entire body -- a coincidental "X - City, ST"-shaped line deep
        in the description must not be mistaken for the company line.
        """
        filler = "\n".join(f"Bullet point number {i} about the role." for i in range(10))
        text = f"Senior QA Engineer\n{filler}\nNot The Company - Charlotte, NC\n"
        job = parse_job(RawSource(source="manual", raw_text=text), load_rules())
        assert job.company is None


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
