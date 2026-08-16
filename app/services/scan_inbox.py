"""Orchestrates `scan`: read job-alert emails over IMAP, extract postings,
dedupe against what is already tracked, and either fully score a posting
(by fetching its real description) or store it as a scoreless stub when
that fetch is blocked.

This is the only module allowed to combine `app.ingest.email_alerts`'s IMAP
I/O with the parsing/scoring pipeline -- the same rule
`app.services.import_job` already follows for one pasted/fetched posting.
`scan_inbox` extends that rule to "many postings found inside many emails,"
reusing `app.services.import_job.import_and_score` for the scored path
(rather than re-deriving its persistence logic) and
`app.ingest.dedupe.find_existing` for every dedupe decision here, so there
is exactly one dedupe matcher in the codebase, not two.

The thin-description rule this module exists to enforce: a posting whose
real description was never read never gets a `fit_score`/`fit_grade`. See
`_build_stub_lead` and the feature spec's "thin-description problem"
section -- `JobLead.fit_score`/`fit_grade` simply stay `None` (the model's
own default), which the CLI then renders as `--`.

`--dry-run` is the one place this module knowingly duplicates a few lines
of `import_and_score`'s composition (`parse_job` -> `score_job` ->
`detect_red_flags` -> `select_variant`, in `_preview_scored_lead`): a dry
run must report what *would* be created without writing a single row, and
`JobRepository`'s methods each commit immediately (see that module's
docstring) -- there is no transaction here to roll back afterward.
`app.services.score_job.rescore` already duplicates this exact same
four-call composition for its own, unrelated reason; this is a third,
equally narrow instance of the same precedent, not a new pattern.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from app.documents.resume_variant_selector import load_variants, select_variant
from app.domain.job import AlertPosting, ParsedJob, RawSource
from app.ingest.dedupe import find_existing
from app.ingest.email_alerts import MailSource, parse_alert_email
from app.ingest.job_url_parser import FetchBlocked, ThinExtraction, import_from_url
from app.ingest.source_normalizer import normalize_source
from app.llm.provider import LLMProvider
from app.parsing.job_parser import parse_job
from app.scoring.fit_score import score_job
from app.scoring.red_flags import detect_red_flags
from app.scoring.scoring_rules import ScoringRules
from app.security.audit_log import AuditLogger, EventType
from app.services.import_job import import_and_score
from app.tracker.models import JobLead
from app.tracker.repository import JobRepository


@dataclass
class ScanSummary:
    messages_scanned: int = 0
    postings_found: int = 0
    already_tracked: int = 0
    scored: list[JobLead] = field(default_factory=list)
    stubs: list[JobLead] = field(default_factory=list)
    dry_run: bool = False


def _stub_job(posting: AlertPosting) -> ParsedJob:
    """The minimal `ParsedJob` a pre-fetch dedupe check needs.

    `description_raw`/`description_clean` are `ParsedJob`'s required,
    non-nullable fields; both are the empty string here -- honest (there is
    no description to report yet), never fabricated placeholder text.
    """
    return ParsedJob(
        role_title=posting.title,
        company=posting.company,
        location=posting.location,
        description_raw="",
        description_clean="",
    )


def _build_stub_lead(posting: AlertPosting) -> JobLead:
    """A scoreless lead. `fit_score`/`fit_grade` are left at `JobLead`'s
    own `None` default -- never a guessed or deflated number for a posting
    whose real description was never read. See the module docstring.
    """
    return JobLead(
        source=normalize_source(posting.url),
        source_url=posting.url,
        role_title=posting.title,
        company=posting.company,
        location=posting.location,
        description_raw="",
        description_clean="",
    )


def _preview_scored_lead(
    job: ParsedJob, source: str, source_url: str | None, rules: ScoringRules
) -> JobLead:
    """Build the same fields `import_and_score` would persist, without
    calling `JobRepository.add` -- the dry-run counterpart of that
    function. See the module docstring for why this small duplication,
    rather than `import_and_score` itself, is used for a dry run.
    """
    fit = score_job(job, rules)
    flags = detect_red_flags(job, fit, rules)
    choice = select_variant(job, fit, load_variants())
    matched = sorted({term for c in fit.components for term in c.matched_terms})
    return JobLead(
        source=source,
        source_url=source_url,
        role_title=job.role_title,
        company=job.company,
        location=job.location,
        remote_status=job.remote_status.value,
        contract_type=job.contract_type.value,
        compensation_text=job.compensation.text,
        min_hourly_rate=job.compensation.min_hourly,
        max_hourly_rate=job.compensation.max_hourly,
        annual_salary_min=job.compensation.annual_min,
        annual_salary_max=job.compensation.annual_max,
        description_raw=job.description_raw,
        description_clean=job.description_clean,
        fit_score=fit.total,
        fit_grade=fit.grade.value,
        resume_variant=choice.variant_id,
        risk_level=flags.risk_level.value,
        red_flags=flags.red_flags,
        matched_keywords=matched,
        score_breakdown=[c.model_dump() for c in fit.components],
    )


def scan_inbox(
    mail_source: MailSource,
    repo: JobRepository,
    provider: LLMProvider,
    rules: ScoringRules,
    *,
    imap_host: str,
    imap_user: str,
    folder: str,
    since: date,
    limit: int | None,
    dry_run: bool,
    fetch_posting: Callable[[str], RawSource] | None = None,
) -> ScanSummary:
    """Fetch new alert emails in `folder` (since the folder's last
    processed UID, further bounded by `since`), parse every posting out of
    them, and either score or stub each one that is not already tracked.

    Never marks, moves, or deletes mail -- `mail_source.fetch_since` is the
    only thing this function calls on the mailbox, and its contract (see
    `app.ingest.email_alerts.MailSource`) is read-only by design.

    `dry_run=True` performs every read this function would normally do
    (mail fetch, posting-page fetch, dedupe lookups) so the preview
    reflects what a real run would decide, but persists nothing: no
    `JobLead`, no audit event, and no updated scan-state UID -- a
    following real scan reprocesses the same messages from scratch.
    """
    fetch = fetch_posting or import_from_url
    audit = AuditLogger(repo)
    summary = ScanSummary(dry_run=dry_run)

    state = repo.get_scan_state(imap_host, imap_user, folder)
    since_uid = state.last_seen_uid if state is not None else 0

    messages = mail_source.fetch_since(folder, since_uid, since, limit)
    summary.messages_scanned = len(messages)
    max_uid = since_uid

    for message in messages:
        max_uid = max(max_uid, message.uid)
        for posting in parse_alert_email(message.raw):
            summary.postings_found += 1

            # Cheap pre-fetch check on the alert's own (possibly a tracking
            # wrapper) URL: if that exact URL is already tracked, skip the
            # network fetch entirely -- this is the common "same digest
            # re-sent" case the feature spec calls out.
            if find_existing(repo, _stub_job(posting), posting.url) is not None:
                summary.already_tracked += 1
                continue

            raw: RawSource | None = None
            if posting.url is not None:
                try:
                    raw = fetch(posting.url)
                except (FetchBlocked, ThinExtraction):
                    raw = None

            if raw is not None:
                job = parse_job(raw, rules)
                # A second, stronger dedupe check against the *final* URL
                # (after `fetch` -- ordinarily `import_from_url` -- has
                # followed any redirect): the alert's tracking URL and an
                # already-tracked posting's stored URL can differ even
                # though they land on the same page. `import_and_score`
                # performs this exact check again internally on the real
                # (non-dry-run) path; running it here first, with identical
                # inputs against unchanged repository state, means its
                # result is already known -- so a hit is handled once, here,
                # for both branches, instead of risking the dry-run branch
                # reporting a false "new" lead that a real run would not
                # actually create.
                if find_existing(repo, job, raw.source_url) is not None:
                    summary.already_tracked += 1
                    continue
                if dry_run:
                    summary.scored.append(
                        _preview_scored_lead(job, raw.source, raw.source_url, rules)
                    )
                else:
                    summary.scored.append(import_and_score(raw, repo, provider, rules))
                continue

            if dry_run:
                summary.stubs.append(_build_stub_lead(posting))
            else:
                saved = repo.add(_build_stub_lead(posting))
                audit.record(
                    EventType.JOB_IMPORTED, job_lead_id=saved.id, source=saved.source, stub=True
                )
                summary.stubs.append(saved)

    if not dry_run:
        repo.save_scan_state(imap_host, imap_user, folder, max_uid)

    return summary
