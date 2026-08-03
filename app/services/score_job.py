"""Recompute fit score -- and everything derived from it -- for an existing lead.

`rescore` re-parses `lead.description_raw` (the untouched original text,
never `description_clean`) and re-runs the same scoring pipeline
`import_and_score` runs at import time: fit score, red flags, and resume
variant all derive from the same `(job, fit)` pair, so all three must be
recomputed together whenever any one of them is.

The brief's reference implementation only refreshed `fit_score`/
`fit_grade`/`score_breakdown` and left `red_flags`, `risk_level`,
`resume_variant`, and `matched_keywords` stale. That leaves a lead
internally inconsistent the moment its scoring inputs (e.g. a re-weighted
`scoring_rules.yml`) change: `fit_grade` could move from D to A while
`red_flags`/`resume_variant` still describe the old score, and
`app.services.build_packet.generate_packet` -- which trusts the persisted
fields -- would build a packet that contradicts what rescoring just
computed. Recomputing the full set here keeps the lead in the same
internally-consistent state after every rescore that it is in right after
import.
"""

from app.documents.resume_variant_selector import load_variants, select_variant
from app.domain.job import RawSource
from app.parsing.job_parser import parse_job
from app.scoring.fit_score import score_job
from app.scoring.red_flags import detect_red_flags
from app.scoring.scoring_rules import ScoringRules
from app.security.audit_log import AuditLogger, EventType
from app.tracker.models import JobLead
from app.tracker.repository import JobRepository


def rescore(job_id: str, repo: JobRepository, rules: ScoringRules) -> JobLead:
    lead = repo.get(job_id)
    if lead is None:
        raise KeyError(f"No job with id {job_id}")

    job = parse_job(RawSource(source=lead.source, raw_text=lead.description_raw), rules)
    fit = score_job(job, rules)
    flags = detect_red_flags(job, fit, rules)
    choice = select_variant(job, fit, load_variants())
    matched = sorted({term for c in fit.components for term in c.matched_terms})

    lead.fit_score = fit.total
    lead.fit_grade = fit.grade.value
    lead.score_breakdown = [c.model_dump() for c in fit.components]
    lead.red_flags = flags.red_flags
    lead.risk_level = flags.risk_level.value
    lead.resume_variant = choice.variant_id
    lead.matched_keywords = matched
    updated = repo.update(lead)

    audit = AuditLogger(repo)
    audit.record(EventType.JOB_SCORED, job_lead_id=job_id, total=fit.total, grade=fit.grade.value)
    audit.record(EventType.RESUME_VARIANT_SELECTED, job_lead_id=job_id, variant=choice.variant_id)
    return updated
