"""Duplicate-detection helpers used before a parsed job is tracked.

`duplicate_key` is part of Task 18's mandated interface, but nothing in
this codebase calls it: `find_existing` delegates straight to
`JobRepository.find_duplicate`, which matches on the raw
`(company, role_title, source_url)` triple rather than a hashed composite
key, and no other module references `duplicate_key` either. It is
implemented and tested here because the interface requires it, not
because it has a consumer -- if a caller (e.g. a future in-memory/session
dedupe cache) is added later, this is where it should reach.
"""

import hashlib

from app.domain.job import ParsedJob
from app.tracker.models import JobLead
from app.tracker.repository import JobRepository

# ASCII "unit separator" -- practically never appears in pasted job text,
# unlike "|", which a company or role name can legitimately contain. Using
# "|" as the join separator lets two different (company, role_title) pairs
# collide onto the same key whenever a literal "|" sits at the field
# boundary, e.g. ("A|B", "C", None) and ("A", "B|C", None) both join to
# "a|b|c|" and would hash identically.
_FIELD_SEP = "\x1f"


def duplicate_key(company: str | None, role_title: str | None, source_url: str | None) -> str:
    """Return a stable, case-insensitive fingerprint for a job identity.

    Whitespace-trimmed and lowercased before hashing so that
    `("Acme", "SDET", url)` and `("acme", "sdet", url)` produce the same
    key.
    """
    parts = [
        (company or "").strip().lower(),
        (role_title or "").strip().lower(),
        (source_url or "").strip().lower(),
    ]
    return hashlib.sha256(_FIELD_SEP.join(parts).encode()).hexdigest()[:16]


def find_existing(repo: JobRepository, job: ParsedJob, source_url: str | None) -> JobLead | None:
    """Return the already-tracked `JobLead` matching `job`, if any.

    Delegates to `JobRepository.find_duplicate`, which already guards the
    all-`None` case (company, role_title, and source_url all missing) so
    that it never treats every unparsed job as a duplicate of the first
    one imported -- see that method's docstring.
    """
    return repo.find_duplicate(job.company, job.role_title, source_url)
