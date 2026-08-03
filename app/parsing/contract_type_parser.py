"""Regex-based classification of a job posting's contract/employment type.

Pure, dependency-free string parsing: no I/O, no network, no LLM calls.
"""

import re

from app.domain.enums import ContractType

# Ordered most-specific first; the first match wins.
#
# "contract to hire" must be checked before the bare "\bw-?2\b" and
# "\bcontract\b" patterns, so a posting like "contract to hire, W2 contract"
# resolves to CONTRACT_TO_HIRE rather than short-circuiting on the W2 or
# bare-contract signal it also contains.
#
# "W2" co-occurring with the word "contract" (e.g. "W2 contract position")
# is checked early as a specific pattern, but the *bare* "\bw-?2\b" token is
# deliberately demoted to a fallback position after FULL_TIME. "W2 employee"
# / "W-2, permanent" is standard US phrasing distinguishing a payroll
# employee from a 1099 contractor -- it says nothing about the engagement
# being a contract, and must not outrank an explicit "full-time"/"permanent"
# signal elsewhere in the posting (e.g. "Full-time, W2, permanent role" is
# FULL_TIME, not W2_CONTRACT). This mirrors the "our client is seeking"
# fix below: a broad/ambiguous token must not beat an explicit, more
# specific signal.
#
# The generic recruiter phrase "our client is seeking" is deliberately split
# out from the more specific staffing-agency phrases ("staffing agency",
# "placement firm/agency") and checked *after* FULL_TIME. Agencies place both
# contractors and permanent hires, so "our client is seeking" says nothing on
# its own about employment type; it must not override an explicit
# "full-time"/"permanent" signal elsewhere in the same posting (e.g. "Our
# client is seeking a full-time permanent engineer" is FULL_TIME, not a
# staffing placement). It is still checked before the bare "\bw-?2\b" and
# "\bcontract\b" fallbacks, since it remains a better-than-nothing signal
# when no explicit employment-type language is present at all.
#
# The bare "\bw-?2\b" and "\bcontract\b" fallbacks sit last, after every
# more specific pattern including "full-time", so they only catch postings
# that use "W2" or "contract" without any of the more specific
# contract-type language.
_PATTERNS: list[tuple[re.Pattern[str], ContractType]] = [
    (re.compile(r"contract[\s-]*to[\s-]*hire|c2h", re.IGNORECASE), ContractType.CONTRACT_TO_HIRE),
    (re.compile(r"\bw-?2\b\s+contract\b", re.IGNORECASE), ContractType.W2_CONTRACT),
    (
        re.compile(r"\b1099\b|independent\s+contractor|corp[\s-]*to[\s-]*corp|c2c", re.IGNORECASE),
        ContractType.INDEPENDENT_1099,
    ),
    (
        re.compile(
            r"consult(?:ing|ant)\s+(?:engagement|role|position)|fractional|freelance",
            re.IGNORECASE,
        ),
        ContractType.CONSULTING,
    ),
    (
        re.compile(r"staffing\s+agency|placement\s+(?:firm|agency)", re.IGNORECASE),
        ContractType.STAFFING_PLACEMENT,
    ),
    (
        re.compile(r"full[\s-]*time|permanent|direct\s+hire|fte\b", re.IGNORECASE),
        ContractType.FULL_TIME,
    ),
    (re.compile(r"our\s+client\s+is\s+seeking", re.IGNORECASE), ContractType.STAFFING_PLACEMENT),
    (re.compile(r"\bw-?2\b", re.IGNORECASE), ContractType.W2_CONTRACT),
    (re.compile(r"\bcontract\b", re.IGNORECASE), ContractType.W2_CONTRACT),
]


def classify_contract_type(text: str) -> ContractType:
    """Classify a job posting's contract/employment type from free-form text.

    Patterns are tried in order; the first match wins. Returns UNKNOWN when
    none of the patterns match.
    """
    for pattern, contract_type in _PATTERNS:
        if pattern.search(text):
            return contract_type
    return ContractType.UNKNOWN
