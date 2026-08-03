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

from app.documents.resume_variant_selector import load_variants, select_variant
from app.domain.job import RawSource
from app.ingest.dedupe import find_existing
from app.llm.provider import LLMProvider
from app.parsing.job_parser import parse_job
from app.scoring.fit_score import score_job
from app.scoring.red_flags import detect_red_flags
from app.scoring.scoring_rules import ScoringRules
from app.security.audit_log import AuditLogger, EventType
from app.tracker.models import JobLead
from app.tracker.repository import JobRepository


def import_and_score(
    raw: RawSource, repo: JobRepository, provider: LLMProvider, rules: ScoringRules
) -> JobLead:
    audit = AuditLogger(repo)
    job = parse_job(raw, rules)

    existing = find_existing(repo, job, raw.source_url)
    if existing is not None:
        audit.record(
            EventType.JOB_IMPORTED, job_lead_id=existing.id, source=raw.source, duplicate=True
        )
        return existing

    fit = score_job(job, rules)
    flags = detect_red_flags(job, fit, rules)
    choice = select_variant(job, fit, load_variants())

    matched = sorted({term for c in fit.components for term in c.matched_terms})
    lead = JobLead(
        source=raw.source,
        source_url=raw.source_url,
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
    saved = repo.add(lead)

    audit.record(EventType.JOB_IMPORTED, job_lead_id=saved.id, source=raw.source)
    audit.record(EventType.JOB_SCORED, job_lead_id=saved.id, total=fit.total, grade=fit.grade.value)
    audit.record(EventType.RESUME_VARIANT_SELECTED, job_lead_id=saved.id, variant=choice.variant_id)
    return saved
