"""Regex-based extraction of pay information from job posting text.

Pure, dependency-free string parsing: no I/O, no network, no LLM calls.
"""

import re

from app.domain.job import Compensation

_MONEY = r"\$\s*([\d,]+(?:\.\d+)?)\s*([kK])?"
_SEP = r"\s*(?:-|–|—|to)\s*"

_HOURLY = re.compile(
    rf"{_MONEY}(?:{_SEP}{_MONEY})?\s*(?:/|per\s+)?\s*(?:hr|hour|hourly)\b",
    re.IGNORECASE,
)
# The period keyword is captured (group 5) rather than merely matched, because an
# unqualified dollar figure (a bonus, a fee, a funding amount) must not be treated
# as a salary just because it is large. A match only counts as annual pay if it
# carries annual context: either this keyword, or a K-suffix on an endpoint.
_ANNUAL = re.compile(
    rf"{_MONEY}(?:{_SEP}{_MONEY})?\s*(?:/|per\s+)?\s*(yr|year|annually|annual)?\b",
    re.IGNORECASE,
)


def _to_float(value: str | None, k_suffix: str | None) -> float | None:
    if value is None:
        return None
    amount = float(value.replace(",", ""))
    return amount * 1000 if k_suffix else amount


def parse_compensation(text: str) -> Compensation:
    """Extract hourly or annual pay from free-form job posting text.

    Hourly rates are checked first (e.g. "$65/hr", "$55 - $70 per hour").
    Annual salaries are checked next, but only when the match carries annual
    context (a period keyword such as "annually"/"per year", or a K-suffix on
    an endpoint such as "$95K"). The `>= 10000` magnitude check is a secondary
    sanity guard on top of that context requirement, not a substitute for it —
    a bare, unqualified dollar figure (a bonus, a fee, a funding amount) is
    never mistaken for a salary merely because it is large.
    """
    hourly = _HOURLY.search(text)
    if hourly:
        low = _to_float(hourly.group(1), hourly.group(2))
        high = _to_float(hourly.group(3), hourly.group(4))
        if high is None:
            high = low
        return Compensation(text=hourly.group(0).strip(), min_hourly=low, max_hourly=high)

    for match in _ANNUAL.finditer(text):
        has_period_keyword = match.group(5) is not None
        has_k_suffix = match.group(2) is not None or match.group(4) is not None
        if not (has_period_keyword or has_k_suffix):
            continue

        low = _to_float(match.group(1), match.group(2))
        high = _to_float(match.group(3), match.group(4))
        if high is None:
            high = low
        if low is not None and low >= 10000:
            return Compensation(text=match.group(0).strip(), annual_min=low, annual_max=high)

    return Compensation()
