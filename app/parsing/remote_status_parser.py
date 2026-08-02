"""Regex-based classification of a job posting's remote work arrangement.

Pure, dependency-free string parsing: no I/O, no network, no LLM calls.
"""

import re

from app.domain.enums import RemoteStatus

# Checked first: a posting that mentions both "hybrid" and "remote" (e.g.
# "hybrid remote, 2 days a week in office") describes a hybrid arrangement,
# not a fully remote one, so hybrid must win that overlap. The second
# alternative catches split-schedule phrasing that never uses the word
# "hybrid" at all, e.g. "3 days onsite, 2 days remote".
_HYBRID = re.compile(r"\bhybrid\b|\bdays?\s+(?:on-?site|in\s+office)\b", re.IGNORECASE)
_REMOTE = re.compile(
    r"\b(?:fully\s+remote|100%\s+remote|remote|work\s+from\s+home|wfh)\b",
    re.IGNORECASE,
)
_ONSITE = re.compile(r"\bon-?site\b|\bin-?office\b|\brelocat(?:e|ion)\b", re.IGNORECASE)


def classify_remote_status(text: str) -> RemoteStatus:
    """Classify a job posting's work arrangement from free-form text.

    Checked in order: hybrid, then remote, then onsite. Hybrid is checked
    first so "hybrid remote" and split-schedule phrasing like "3 days
    onsite, 2 remote" are classified as HYBRID rather than short-circuiting
    on the bare "remote" or "onsite" match they also contain. Remote is
    checked before onsite, so a posting that mentions both in unrelated
    sentences without any hybrid or split-schedule cue (e.g. "remote-first
    culture... occasional onsite team offsites") resolves to REMOTE rather
    than ONSITE — a defensible default in the absence of a clearer signal.

    Returns UNKNOWN when none of the patterns match.
    """
    if _HYBRID.search(text):
        return RemoteStatus.HYBRID
    if _REMOTE.search(text):
        return RemoteStatus.REMOTE
    if _ONSITE.search(text):
        return RemoteStatus.ONSITE
    return RemoteStatus.UNKNOWN
