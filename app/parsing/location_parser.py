"""Regex-based extraction of a city/state location from job posting text.

Pure, dependency-free string parsing: no I/O, no network, no LLM calls.
"""

import re

# Words that describe a work arrangement rather than a place. Some postings
# write their "Location:" field as "Remote, US" or "Hybrid, NC" — that has
# the exact shape (capitalized word, comma, two uppercase letters) of a real
# city/state pair, so these specific known offenders are excluded by name
# rather than matched as places. This is not a city database; it is a
# denylist of the small, enumerable set of remote-status words that share
# the city/state shape.
_NON_LOCATION_WORDS = r"remote|hybrid|onsite|on-site|anywhere"

_CITY_STATE = re.compile(
    r"\b(?!(?i:" + _NON_LOCATION_WORDS + r")\b)"
    r"([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?),\s*([A-Z]{2})\b"
)


def parse_location(text: str) -> str | None:
    """Extract a "City, ST" location from free-form job posting text.

    Matches a capitalized word (optionally two, to catch cities such as
    "Fort Mill") followed by a comma and a two-letter uppercase state code.
    The trailing word boundary after the state code means a three-letter
    token like "USA" is never mistaken for a two-letter abbreviation, and
    trailing content after the match (e.g. "(Hybrid)" or "with occasional
    travel") is tolerated because the match itself only spans the
    city/state, not the rest of the sentence.

    Known work-arrangement words ("Remote", "Hybrid", "Onsite", "Anywhere")
    are excluded from the city position: without this, "Remote, US" or
    "Hybrid, NC" would be misread as a place name, since the shape alone is
    indistinguishable from a genuine city/state pair.

    Returns None when no city/state pair is found.
    """
    match = _CITY_STATE.search(text)
    if not match:
        return None
    return f"{match.group(1)}, {match.group(2)}"
