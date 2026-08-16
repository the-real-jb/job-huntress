"""Splits a compressed "card" string -- an alert digest link's anchor text,
or the line immediately preceding a job link in a plain-text digest -- into
a clean job title plus, when the split is confidently anchored, a leftover
company candidate.

Pure, dependency-free string parsing: no I/O, no network, no LLM calls.
`app.ingest.email_alerts`'s module docstring already explains why a single
shared heuristic (anchor text = title, nearby text = company/location) is
used for every alert provider; this module exists because that heuristic
sometimes hands back a title that is really the *whole* card squashed into
one string, in a handful of recurring shapes:

- `Title - Company - Source` / `Title — Company — Source`
- `Title — Company — City, ST`
- `Title at Company`
- `Company: Title`

Every split is gated on *confident* recognition of the piece being
dropped: a location (`app.parsing.location_parser.parse_location`), a
work-mode token (`app.parsing.remote_status_parser.classify_remote_
status`), or -- via the `is_noise` callback every public function here
takes as a required keyword argument -- a known job board's name. Board-
name recognition needs `app.ingest.source_normalizer.normalize_source`,
which lives in the ingest layer and is therefore out of reach from here
(`tests/unit/test_layer_boundaries.py` AST-enforces that `app/parsing`
never imports `app.ingest`); `app.ingest.email_alerts` is the only caller,
and it passes an `is_noise` that layers a board-name check for the
posting's own URL on top of `is_location_or_work_mode` below.

When nothing about a string confidently matches one of the four shapes,
every function here returns the input unchanged, mirroring `app.parsing.
job_parser._extract_company`'s own refusal to guess a company out of
unstructured prose: a wrong company name is worse than none, since it
would land in the packet header, the export filename, and the dedupe key.
A title that merely contains a bare separator whose far side is not
recognized -- "Engineer - Platform", "Manager, Data" -- is returned
byte-for-byte untouched, not mangled into a false split.
"""

import re
from collections.abc import Callable

from app.domain.enums import RemoteStatus
from app.parsing.job_parser import _CTA_LINES, _ROLE_LABEL_PREFIX
from app.parsing.location_parser import parse_location
from app.parsing.remote_status_parser import classify_remote_status

# Em dash, en dash, or a hyphen padded with spaces on both sides -- the same
# separator `app.parsing.job_parser._COMPANY_SEPARATOR` uses, and for the
# identical reason: a bare, unspaced hyphen appears constantly inside
# ordinary words ("end-to-end") and ranges, and is never a card-field
# separator.
_CARD_SEPARATOR = re.compile(r"\s*[—–]\s*|\s+-\s+")

# "Title at Company" -- a whole-word, single-occurrence " at " is a strong,
# almost unambiguous employer signal inside a job title, unlike a bare
# hyphen, which real titles use constantly ("Engineer - Platform").
_AT_SEPARATOR = re.compile(r"\s+at\s+", re.IGNORECASE)

# "Company: Title" -- anchored at the very start, mirroring `_ROLE_LABEL_
# PREFIX`'s own start-anchoring, and bounded to a plausible company-name
# length so a genuine sentence with an early colon ("Note: some detail")
# is not mistaken for this shape.
_LEADING_LABEL = re.compile(r"^([^:\n]{2,60}):\s*(.+)$")

IsNoise = Callable[[str], bool]


def split_card_segments(text: str) -> list[str]:
    """Split `text` on em dash / en dash / padded-hyphen separators into
    stripped, non-empty segments.

    A string with no such separator -- or one that only ever produces a
    single non-empty piece, e.g. a bare comma-separated title like
    "Manager, Data" -- yields a single-item list. Every caller here treats
    that as "nothing to split."
    """
    return [segment.strip() for segment in _CARD_SEPARATOR.split(text) if segment.strip()]


def is_location_or_work_mode(segment: str) -> bool:
    """True when `segment` is, entirely on its own, confidently a location
    or a work-mode declaration -- the two noise kinds this module can
    recognize with no I/O at all. See the module docstring for why
    board-name recognition is deliberately not included here.
    """
    if parse_location(segment) is not None:
        return True
    return classify_remote_status(segment) is not RemoteStatus.UNKNOWN


def _looks_like_company_lead(lead: str) -> bool:
    if not lead:
        return False
    if lead.lower() in _CTA_LINES:
        return False
    if _ROLE_LABEL_PREFIX.match(lead + ":"):
        return False
    return not is_location_or_work_mode(lead)


def _split_by_label(text: str) -> tuple[str, str] | None:
    """Recognize the `Company: Title` shape. Returns `(company, title)`, or
    None when the text does not open with a plausible company label --
    including when the label is actually one of job_parser's own role
    labels ("Role:", "Job Title:", "Position:", "Title:"), reusing
    `_ROLE_LABEL_PREFIX` rather than a second, parallel label list.
    """
    match = _LEADING_LABEL.match(text.strip())
    if not match:
        return None
    lead, rest = match.group(1).strip(), match.group(2).strip()
    if not rest or not _looks_like_company_lead(lead):
        return None
    return lead, rest


def _split_by_at(text: str, is_noise: IsNoise) -> tuple[str, str] | None:
    """Recognize the `Title at Company` shape. Returns `(title, company)`,
    or None when there is not exactly one whole-word " at " separator, or
    the right-hand side is not a plausible company name.

    The company side is passed through `strip_trailing_noise` before the
    plausibility check, so the common compound form "Title at Company -
    City, ST" (an "at" shape whose company half also carries a trailing
    location) is cleaned up rather than rejected outright.
    """
    parts = _AT_SEPARATOR.split(text)
    if len(parts) != 2:
        return None
    title, candidate = parts[0].strip(), parts[1].strip()
    if not title or not candidate:
        return None
    candidate = strip_trailing_noise(candidate, is_noise=is_noise)
    if not candidate[:1].isupper() or is_noise(candidate):
        return None
    return title, candidate


def split_title_and_company(text: str, *, is_noise: IsNoise) -> tuple[str, str | None]:
    """Split a "card" string into a clean `role_title` and, when the split
    is confidently anchored, a company candidate.

    Tries, in order: the `Company: Title` label shape, the `Title at
    Company` shape, then the dash/em-dash multi-segment shape (`Title -
    Company - Source`, `Title — Company — City, ST`). The dash shape only
    ever splits when the *last* segment is confidently recognized by
    `is_noise` -- a location, a work-mode token, or (via the caller's
    board-aware `is_noise`) a known job board's name -- and exactly one
    segment is left over between the title and that dropped tail. Any
    other shape (no recognized tail, or more than one leftover segment)
    returns `text` unchanged.

    This is what keeps a title that legitimately contains a separator --
    "Engineer - Platform", "Manager, Data" -- intact: neither has a
    confidently-recognized trailing segment (a bare comma is not even a
    recognized separator, and "Platform" is not a location, work mode, or
    board name), so both come back exactly as given, with `company` left
    `None`.
    """
    label_split = _split_by_label(text)
    if label_split is not None:
        company, title = label_split
        return title, company

    at_split = _split_by_at(text, is_noise)
    if at_split is not None:
        return at_split

    segments = split_card_segments(text)
    if len(segments) < 2 or not is_noise(segments[-1]):
        return text, None

    remaining = segments[:-1]
    title = remaining[0]
    candidates = remaining[1:]
    if not candidates:
        return title, None
    if len(candidates) == 1 and not is_noise(candidates[0]):
        return title, candidates[0]
    return text, None


def strip_trailing_noise(text: str, *, is_noise: IsNoise) -> str:
    """Drop a single, confidently-recognized trailing segment (a location,
    a work-mode token, or -- via the caller's board-aware `is_noise` -- a
    known job board's name) from `text`, returning what is left.

    Used to clean up a value that already occupies a company "slot" (e.g.
    a job card's second structural text line) but that itself packs a
    location or board name onto the end, such as "Meridian Financial —
    Charlotte, NC". Returns `text` unchanged when there is no recognized
    trailing segment to drop, or when more than one segment would be left
    over -- the same conservative "leave it alone rather than guess" rule
    `split_title_and_company` follows.
    """
    segments = split_card_segments(text)
    if len(segments) < 2 or not is_noise(segments[-1]):
        return text
    remaining = segments[:-1]
    return remaining[0] if len(remaining) == 1 else text
