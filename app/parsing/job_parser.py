"""Composes the five field extractors into a single `ParsedJob`.

Pure, dependency-free string parsing: no I/O, no network, no LLM calls.
`parse_job` calls each of the Task 4-7 extractors independently on the same
raw text and assembles their results into a `ParsedJob`. Two small pieces
of derivation logic live here rather than in a dedicated extractor: `_clean`
normalizes the posting text for display, and `_first_line` derives a
`role_title` fallback (skipping a small, bounded set of call-to-action
lines -- see its docstring). An `ExtractionNote` is recorded for every
field the rules engine could not fill in.

Company extraction is deliberately narrow. A company name floating in
free-form prose is drawn from an unbounded vocabulary with no reliable
rules-based signal, and guessing there produces worse data than a null --
that case is intentionally left unattempted, exactly like `_first_line`'s
documented refusal to detect a leading company-banner line. But two
*structured* forms are exactly as reliable as the `Location:` line this
module already trusts, because real postings emit them constantly:

- a labelled line (`Company:`, `Employer:`, `Organization:`), and
- the common `<Company> — <City>, <ST>` / `<Company> - <City>, <ST>`
  second-line form, verified by reusing `parse_location` on the remainder
  rather than guessing from shape alone -- and, just as commonly, the
  `<Company> - Remote (US)` remote-role form, verified the same way by
  reusing `classify_remote_status` (from `remote_status_parser`) on the
  remainder's leading word instead of a second, parallel remote/hybrid/
  onsite keyword list.

`_extract_company` attempts both, in that order, on the early lines of the
posting, and rejects a candidate that is obviously not a company (a CTA
line, the role title itself, or something `parse_location` would treat as
a place). When neither form matches confidently, `company` stays `None`
and an `ExtractionNote` records the (genuine, failed) attempt -- the same
`attempted=True` shape as a missing `location` or `compensation`, not the
structurally distinct "never attempted" case `ExtractionNote.attempted`
exists to model. A wrong company name is worse than none: it would land in
the packet header, the export filename, and the dedupe key.
"""

import re

from app.domain.enums import RemoteStatus
from app.domain.job import ExtractionNote, ParsedJob, RawSource
from app.parsing.compensation_parser import parse_compensation
from app.parsing.contract_type_parser import classify_contract_type
from app.parsing.location_parser import parse_location
from app.parsing.remote_status_parser import classify_remote_status
from app.parsing.skill_extractor import extract_skills
from app.scoring.scoring_rules import ScoringRules

_WHITESPACE = re.compile(r"[ \t]+")
_BLANK_LINES = re.compile(r"\n{3,}")

_COMPANY_NOT_FOUND_REASON = (
    "no labelled 'Company:'/'Employer:'/'Organization:' line and no "
    "'<Company> - <City>, <ST>' pattern found on an early line -- a "
    "company name floating in unstructured prose is not guessed, since a "
    "wrong value is worse than none"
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
    Unlike a CTA phrase, a company name floating in prose is drawn from an
    unbounded vocabulary with no reliable rules-based signal to detect it,
    so guessing would risk producing worse data than the honest (if
    occasionally wrong-looking) literal line -- the same reasoning that
    keeps `_extract_company` below from ever guessing at unstructured
    prose, restricting itself to two structured forms instead.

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


# Only the two structured forms below are attempted -- see the module
# docstring for why a company name loose in prose is out of scope. Both
# scans are bounded to a small number of early, non-blank lines: these
# forms only ever appear in a posting's header block, mirroring the same
# "small and bounded" justification `_CTA_LINES` and `_first_line` rely on,
# rather than risking a false match somewhere deep in the body text.
_COMPANY_SCAN_LINES = 6

_LABELLED_COMPANY_PREFIX = re.compile(r"(?i)^(?:company|employer|organization)\s*:\s*")

# Em dash, en dash, or a hyphen padded with spaces on both sides. A bare,
# unspaced hyphen is deliberately excluded -- it appears constantly inside
# ordinary words and ranges ("end-to-end", "12-month", "$70-90/hr") that
# are not a company/location separator.
_COMPANY_SEPARATOR = re.compile(r"\s*[—–]\s*|\s+-\s+")


def _early_nonblank_lines(text: str, limit: int) -> list[str]:
    lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        lines.append(stripped)
        if len(lines) == limit:
            break
    return lines


def _is_rejected_company_candidate(candidate: str, role_title: str | None) -> bool:
    """Reject a candidate that is obviously not a company name.

    Three cheap, reliable signals rule a candidate out: it is a known CTA
    line (the same denylist `_first_line` uses), it is exactly the role
    title (the separator or label matched some other field, not a company
    line), or `parse_location` would itself treat it as a place -- e.g. a
    `Location:`-style line that happens to also contain a bare hyphen. Any
    of these means the candidate is not evidence of a company at all, so
    the caller must fall through rather than accept a wrong value.
    """
    if not candidate:
        return True
    if candidate.lower() in _CTA_LINES:
        return True
    if role_title is not None and candidate.lower() == role_title.lower():
        return True
    return parse_location(candidate) is not None


def _extract_labelled_company(lines: list[str]) -> str | None:
    """Return the value of a `Company:`/`Employer:`/`Organization:` line."""
    for line in lines:
        match = _LABELLED_COMPANY_PREFIX.match(line)
        if match:
            candidate = line[match.end() :].strip()
            return candidate or None
    return None


_LEADING_WORD = re.compile(r"[A-Za-z][A-Za-z-]*")


def _is_recognized_work_mode_remainder(remainder: str) -> bool:
    """Return whether `remainder` opens with a genuine work-mode word.

    Covers the extremely common `<Company> - Remote (US)` remote-role
    form -- the separator's remainder is a work-mode declaration, not a
    location, so `parse_location` alone (which correctly excludes "Remote"
    from the city position -- see `location_parser`) never matches it.

    Reuses `classify_remote_status` -- the same rules-based classifier the
    rest of this module already trusts for a posting's overall remote/
    hybrid/onsite status, negation handling included -- rather than
    re-deriving a second remote/hybrid/onsite keyword list here.
    `_LEADING_WORD` itself performs no classification; it only carves off
    the remainder's first word (e.g. "Remote" out of "Remote (US)", or
    "Hybrid" out of "Hybrid, Charlotte NC") so the classification stays
    anchored at the very start of the (stripped) remainder -- mirroring
    the location branch below, which likewise only accepts a match
    anchored at the start of `after`. Without that anchor, a line that
    merely *mentions* "remote" or "hybrid" somewhere later, in an
    unrelated sentence, could be mistaken for this structured field.

    A trailing region qualifier ("(US)", "- US", "US-based", "Worldwide")
    or an additional location ("Hybrid, Charlotte NC") is tolerated after
    the leading word, exactly as trailing content is already tolerated
    after a matched location (see `test_separator_form_tolerates_trailing_
    content_after_the_location`).
    """
    leading = _LEADING_WORD.match(remainder)
    if leading is None:
        return False
    return classify_remote_status(leading.group(0)) is not RemoteStatus.UNKNOWN


def _extract_separator_company(lines: list[str]) -> str | None:
    """Return the company half of a `<Company> — <City>, <ST>` line, or of
    the equally common `<Company> - Remote (US)` remote-role form.

    Reuses `parse_location` on the text after the separator rather than a
    second city/state regex: the remainder is only trusted as a location
    (and thus the text before it trusted as a company) when
    `parse_location` finds a match anchored at the very start of the
    (stripped) remainder -- not merely somewhere inside it, which would
    risk matching an unrelated city/state mentioned later in the same
    line. When that fails, `_is_recognized_work_mode_remainder` gives the
    remainder a second, equally conservative chance via
    `classify_remote_status` -- see its docstring.
    """
    for line in lines:
        match = _COMPANY_SEPARATOR.search(line)
        if not match:
            continue
        before, after = line[: match.start()], line[match.end() :]
        stripped_after = after.strip()
        location = parse_location(after)
        is_location_remainder = location is not None and stripped_after.startswith(location)
        if not is_location_remainder and not _is_recognized_work_mode_remainder(stripped_after):
            continue
        candidate = before.strip()
        if candidate:
            return candidate
    return None


def _extract_company(text: str, role_title: str | None) -> str | None:
    """Extract a company name from the two structured forms this module
    trusts -- see the module docstring. Returns `None`, never a guess,
    when neither form matches confidently on an early line of the posting.
    """
    lines = _early_nonblank_lines(text, _COMPANY_SCAN_LINES)

    labelled = _extract_labelled_company(lines)
    if labelled is not None and not _is_rejected_company_candidate(labelled, role_title):
        return labelled

    separator = _extract_separator_company(lines)
    if separator is not None and not _is_rejected_company_candidate(separator, role_title):
        return separator

    return None


def parse_job(raw: RawSource, rules: ScoringRules) -> ParsedJob:
    """Extract every rules-derivable field from `raw.raw_text`.

    Calls each of the five Task 4-7 extractors independently on the same
    raw text and assembles their results into a `ParsedJob`, recording an
    `ExtractionNote` for every field the rules engine could not fill in --
    including `company`, which is now genuinely attempted (see module
    docstring) and, on failure, carries a note with the default
    `attempted=True`, exactly like `location`, `compensation`, and
    `role_title`. Never raises on malformed or empty input: every field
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

    company = _extract_company(text, role_title)
    if company is None:
        notes.append(ExtractionNote(field="company", reason=_COMPANY_NOT_FOUND_REASON))

    return ParsedJob(
        role_title=role_title,
        company=company,
        location=location,
        remote_status=classify_remote_status(text),
        contract_type=classify_contract_type(text),
        compensation=compensation,
        description_raw=text,
        description_clean=_clean(text),
        matched_skills=extract_skills(text, rules),
        extraction_notes=notes,
    )
