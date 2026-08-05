"""Duplicate-detection helpers used before a parsed job is tracked.

`duplicate_key` folds `description_raw` into its fingerprint, in addition
to Task 18's original `(company, role_title, source_url)` triple, because
`find_existing` needs it to close a real false-positive hole: `app.
parsing.job_parser` only populates `company` for two narrow, structured
forms (a labelled line, or a `<Company> — <City>, <ST>` line), so plenty of
real postings still leave it `None`, and manual paste -- this tool's
primary ingest path -- routinely carries no `source_url` either.
`JobRepository.find_duplicate` matching on `(None, role_title, None)`
alone means *any* two postings that happen to share a role title (e.g.
"QA Automation Engineer", which repeats constantly across postings) look
identical to it, even though nothing about their content actually agrees.
Left unguarded, `find_existing` would then hand a caller back the first
job's already-scored `JobLead` for the second, unrelated posting -- a
silent data-loss bug, not a theoretical one (see the task-20 report for a
reproduction: an $80/hr remote job and a $40/hr onsite job with a
relocation requirement, both titled "QA Automation Engineer", collapsed
into one lead with the first job's score).

`find_existing` therefore only trusts a `find_duplicate` hit when a real
identity signal backs it up: a matching non-null `source_url`, or (via
`duplicate_key`, which folds `description_raw` into its fingerprint)
identical posting text. A shared role title with no company and no URL on
either side is not, by itself, evidence of anything.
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


def duplicate_key(
    company: str | None,
    role_title: str | None,
    source_url: str | None,
    description_raw: str | None = None,
) -> str:
    """Return a stable, case-insensitive fingerprint for a job identity.

    Whitespace-trimmed and lowercased before hashing so that
    `("Acme", "SDET", url)` and `("acme", "sdet", url)` produce the same
    key.

    `description_raw` is optional and defaults to `None` so Task 18's
    original 3-argument call sites (see `tests/unit/test_dedupe.py`) keep
    working unchanged. `find_existing` below is the one caller that
    supplies it: `company`/`role_title`/`source_url` alone are not a
    reliable enough identity signal when `company` is never populated and
    `source_url` is frequently absent (see module docstring), so the
    posting's own text is folded in as the tie-breaker.
    """
    parts = [
        (company or "").strip().lower(),
        (role_title or "").strip().lower(),
        (source_url or "").strip().lower(),
        (description_raw or "").strip().lower(),
    ]
    return hashlib.sha256(_FIELD_SEP.join(parts).encode()).hexdigest()[:16]


def find_existing(repo: JobRepository, job: ParsedJob, source_url: str | None) -> JobLead | None:
    """Return the already-tracked `JobLead` matching `job`, if any.

    `JobRepository.find_duplicate` matches on the raw `(company,
    role_title, source_url)` triple and already guards the all-`None`
    case. That is not enough on its own: `company` is only populated by
    `parse_job` for two narrow, structured forms, so it is still `None`
    for plenty of real postings, and a manual paste (this tool's primary
    ingest path) very often has no `source_url` either, so a
    `find_duplicate` hit under those conditions means only "same
    role_title" -- not a reliable identity signal.

    A hit is trusted here only when a real signal backs it up:

    - a matching non-null `source_url` (the strongest signal available), or
    - (via `duplicate_key`, which folds `description_raw` into its
      fingerprint) identical posting text.

    Anything else falls through to `None` so the caller creates a new
    lead instead of silently merging two different postings that happen
    to share a title.
    """
    candidate = repo.find_duplicate(job.company, job.role_title, source_url)
    if candidate is None:
        return None

    if source_url is not None and candidate.source_url == source_url:
        return candidate

    existing_key = duplicate_key(
        candidate.company, candidate.role_title, candidate.source_url, candidate.description_raw
    )
    new_key = duplicate_key(job.company, job.role_title, source_url, job.description_raw)
    if existing_key == new_key:
        return candidate

    return None
