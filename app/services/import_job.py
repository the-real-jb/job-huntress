"""Import -> parse -> score -> persist: the first half of the full job loop.

`import_and_score` is the only place raw posting text becomes a persisted,
graded `JobLead`. It composes five modules that never talk to each other
directly: `app.parsing.job_parser` (pure), `app.scoring.fit_score` and
`app.scoring.red_flags` (pure), `app.documents.resume_variant_selector`
(reads a config file, no network), and `app.ingest.dedupe` /
`app.tracker.repository` (I/O). `app.security.audit_log` records what
happened; it never gates or alters the import itself.

Re-importing an already-tracked job (same company/role_title/source_url,
per `JobRepository.find_duplicate`) returns the existing `JobLead` rather
than creating a second row -- but the *attempt* is still worth knowing
about. The brief's reference implementation returned early with no audit
trail of the attempt at all; this records a `JOB_IMPORTED` event with
`duplicate=True` in its payload instead of inventing a ninth event type --
`app.security.audit_log`'s module docstring fixes the vocabulary at eight
named events, and a re-import is still, at heart, an import attempt.
"""

from app.documents.resume_variant_selector import load_variants
from app.domain.job import RawSource
from app.ingest.dedupe import find_existing
from app.llm.provider import LLMProvider
from app.scoring.scoring_rules import ScoringRules
from app.security.audit_log import AuditLogger, EventType
from app.services.analyze_posting import analyze_posting
from app.tracker.models import JobLead
from app.tracker.repository import JobRepository


def import_and_score(
    raw: RawSource, repo: JobRepository, provider: LLMProvider, rules: ScoringRules
) -> JobLead:
    audit = AuditLogger(repo)
    analysis = analyze_posting(raw, rules, load_variants())

    existing = find_existing(repo, analysis.parsed_job, raw.source_url)
    if existing is not None:
        audit.record(
            EventType.JOB_IMPORTED, job_lead_id=existing.id, source=raw.source, duplicate=True
        )
        return existing

    saved = repo.add(analysis.lead.to_job_lead())

    audit.record(EventType.JOB_IMPORTED, job_lead_id=saved.id, source=raw.source)
    audit.record(
        EventType.JOB_SCORED,
        job_lead_id=saved.id,
        total=analysis.fit.total,
        grade=analysis.fit.grade.value,
    )
    audit.record(
        EventType.RESUME_VARIANT_SELECTED,
        job_lead_id=saved.id,
        variant=analysis.variant.variant_id,
    )
    return saved
