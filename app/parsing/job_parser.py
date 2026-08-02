"""Composes the five field extractors into a single `ParsedJob`.

Pure orchestration, dependency-free string parsing: no I/O, no network, no
LLM calls. Each extractor is called independently on the same raw text;
this module's only responsibility is wiring their outputs into `ParsedJob`
and recording an `ExtractionNote` for every field the rules engine could
not fill in.

Company is deliberately never extracted here. There is no reliable
rules-based signal for a company name in free-form posting text, and
guessing produces worse data than a null -- so `company` is always `None`
and always carries a note explaining that it was never attempted, not
attempted and failed. A later red-flag check needs that distinction so it
does not raise a spurious flag on every single job; filling `company` in
is left to the LLM enhancement layer or manual entry.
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
    """Return the first non-blank line of `text`, stripped, or None.

    This is a best-effort heuristic used as the `role_title` fallback: most
    postings open with the role title. It is taken literally, with no
    attempt to detect or skip a leading company banner or an "Apply now"
    CTA line -- there is no reliable rules-based signal to distinguish
    those from a genuine one-line title, and guessing would risk producing
    worse data than the honest (if occasionally wrong-looking) literal
    first line.
    """
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return None


def parse_job(raw: RawSource, rules: ScoringRules) -> ParsedJob:
    """Extract every rules-derivable field from `raw.raw_text`.

    Calls each of the five Task 4-7 extractors independently on the same
    raw text and assembles their results into a `ParsedJob`, recording an
    `ExtractionNote` for every field the rules engine could not fill in
    (including `company`, which is never attempted -- see module
    docstring). Never raises on malformed or empty input: every field that
    can be absent resolves to `None` or an empty default plus a note.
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

    notes.append(ExtractionNote(field="company", reason=_COMPANY_NOTE_REASON))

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
