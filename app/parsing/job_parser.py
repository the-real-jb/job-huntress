"""Composes the five field extractors into a single `ParsedJob`.

Pure, dependency-free string parsing: no I/O, no network, no LLM calls.
`parse_job` calls each of the Task 4-7 extractors independently on the same
raw text and assembles their results into a `ParsedJob`. Two small pieces
of derivation logic live here rather than in a dedicated extractor: `_clean`
normalizes the posting text for display, and `_first_line` derives a
`role_title` fallback (skipping a small, bounded set of call-to-action
lines -- see its docstring). An `ExtractionNote` is recorded for every
field the rules engine could not fill in.

Company is deliberately never extracted here. Unlike a CTA line, a company
name is drawn from an unbounded vocabulary with no reliable rules-based
signal, and guessing produces worse data than a null -- so `company` is
always `None` and always carries a note with `attempted=False`, marking it
structurally distinct from a field that was looked for and not found. A
later red-flag check relies on that distinction so it does not raise a
spurious flag on every single job; filling `company` in is left to the LLM
enhancement layer or manual entry.
"""

import re

from app.domain.job import ExtractionNote, ParsedJob, RawSource
from app.parsing.compensation_parser import parse_compensation
from app.parsing.contract_type_parser import classify_contract_type
from app.parsing.location_parser import parse_location
from app.parsing.remote_status_parser import classify_remote_status
from app.parsing.skill_extractor import extract_skills
from app.scoring.scoring_rules import ScoringRules

_WHITESPACE = re.compile(r"[ \t]+")
_BLANK_LINES = re.compile(r"\n{3,}")

_COMPANY_NOTE_REASON = (
    "company is never extracted by the rules engine -- no reliable "
    "rules-based signal exists, and guessing would produce worse data "
    "than a null; not attempted here, deferred to the LLM enhancement "
    "layer or manual entry"
)

# Call-to-action / navigation lines some scrapers include verbatim ahead of
# the real title (e.g. "Apply Now\nSenior QA Engineer..."). This is a small,
# bounded vocabulary -- unlike a company name, which is drawn from
# effectively unbounded text -- so, mirroring the denylist approach
# `location_parser._NON_LOCATION_WORDS` uses for work-arrangement words,
# known CTA/navigation phrases are skipped by matching the *entire*
# stripped line, case-insensitively. A real title that merely begins with a
# shared word (e.g. "Apply Platform Engineer") does not match, since the
# whole line must equal one of these phrases, not merely contain one.
_CTA_LINES = frozenset(
    {
        "apply now",
        "apply today",
        "click to apply",
        "click here to apply",
        "back to jobs",
        "back to job search",
        "share this job",
        "job description",
    }
)

# A scraped posting's first line is often a labelled field ("Role: AI QA
# Engineer") rather than the bare title. Anchored at the start of the line
# so it only strips a genuine label prefix -- a title that merely contains
# a colon later on (e.g. "Engineer: Platform") is untouched, since the
# match must begin at position 0.
_ROLE_LABEL_PREFIX = re.compile(r"(?i)^(?:role|job title|position|title)\s*:\s*")


def _strip_label(line: str) -> str:
    return _ROLE_LABEL_PREFIX.sub("", line, count=1)


def _clean(text: str) -> str:
    """Return a normalized, human-readable form of `text`.

    Collapses runs of spaces/tabs to a single space and runs of 3+
    newlines down to a single blank line. This is a display/readability
    transform only -- `description_raw` (the untouched input) is what
    downstream re-parsing consumes, never this cleaned form.
    """
    collapsed = _WHITESPACE.sub(" ", text)
    return _BLANK_LINES.sub("\n\n", collapsed).strip()


def _first_line(text: str) -> str | None:
    """Return the first non-CTA, non-blank line of `text`, stripped, or None.

    This is a best-effort heuristic used as the `role_title` fallback: most
    postings open with the role title, sometimes preceded by a scraped
    call-to-action or navigation line such as "Apply Now" or "Back to
    Jobs". Those lines are a small, bounded vocabulary (`_CTA_LINES`) and
    are skipped by exact, case-insensitive whole-line match, so a real
    title is never discarded just for sharing a word with a CTA phrase
    (e.g. "Apply Platform Engineer" survives intact).

    A leading field label ("Role:", "Job Title:", "Position:", "Title:") is
    also stripped from whatever line is returned, since many postings open
    with the title as a labelled field rather than bare text. The strip is
    anchored to the start of the line, so a title that merely *contains* a
    colon later on (e.g. "Engineer: Platform") is returned unmangled.

    No attempt is made to detect or skip a leading company banner line.
    Unlike a CTA phrase, a company name is drawn from an unbounded
    vocabulary with no reliable rules-based signal to detect it, so
    guessing would risk producing worse data than the honest (if
    occasionally wrong-looking) literal line -- the same reasoning that
    keeps company extraction out of this module entirely.

    If every non-blank line is a CTA phrase, falls back to the first
    non-blank line rather than reporting no title at all. Only text with
    zero non-blank lines (empty or whitespace-only input) returns None.
    """
    first_non_blank: str | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if first_non_blank is None:
            first_non_blank = stripped
        if stripped.lower() not in _CTA_LINES:
            return _strip_label(stripped)
    return _strip_label(first_non_blank) if first_non_blank is not None else None


def parse_job(raw: RawSource, rules: ScoringRules) -> ParsedJob:
    """Extract every rules-derivable field from `raw.raw_text`.

    Calls each of the five Task 4-7 extractors independently on the same
    raw text and assembles their results into a `ParsedJob`, recording an
    `ExtractionNote` for every field the rules engine could not fill in
    (including `company`, which is never attempted -- see module
    docstring -- and whose note carries `attempted=False` rather than the
    default `True`). Never raises on malformed or empty input: every field
    that can be absent resolves to `None` or an empty default plus a note.
    """
    text = raw.raw_text
    notes: list[ExtractionNote] = []

    location = parse_location(text)
    if location is None:
        notes.append(ExtractionNote(field="location", reason="no city/state pattern found"))

    compensation = parse_compensation(text)
    if compensation.text is None:
        notes.append(ExtractionNote(field="compensation", reason="no rate or salary found"))

    role_title = _first_line(text)
    if role_title is None:
        notes.append(ExtractionNote(field="role_title", reason="posting is empty"))

    notes.append(
        ExtractionNote(field="company", reason=_COMPANY_NOTE_REASON, attempted=False)
    )

    return ParsedJob(
        role_title=role_title,
        company=None,
        location=location,
        remote_status=classify_remote_status(text),
        contract_type=classify_contract_type(text),
        compensation=compensation,
        description_raw=text,
        description_clean=_clean(text),
        matched_skills=extract_skills(text, rules),
        extraction_notes=notes,
    )
