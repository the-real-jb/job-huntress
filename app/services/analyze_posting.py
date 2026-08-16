"""Pure, deterministic composition of posting parsing and scoring."""

from app.documents.resume_variant_selector import select_variant
from app.domain.analysis import AnalyzedPosting, FindingDraft
from app.domain.content_hash import canonical_json_hash
from app.domain.job import ParsedJob, RawSource
from app.domain.scoring import FitResult, RedFlagResult
from app.domain.variants import ResumeVariant, VariantChoice
from app.parsing.job_parser import parse_job
from app.scoring.fit_score import score_job
from app.scoring.red_flags import detect_red_flags
from app.scoring.scoring_rules import ScoringRules
from app.tracker.models import JobLead


def analyze_posting(
    raw: RawSource,
    rules: ScoringRules,
    variants: tuple[ResumeVariant, ...],
    *,
    company: str | None = None,
    role_title: str | None = None,
) -> AnalyzedPosting:
    """Analyze one posting without persistence, logging, network, or LLM I/O."""
    parsed = parse_job(raw, rules)
    parsed = parsed.model_copy(
        update={
            "company": company if company is not None else parsed.company,
            "role_title": role_title if role_title is not None else parsed.role_title,
        }
    )
    fit = score_job(parsed, rules)
    risk = detect_red_flags(parsed, fit, rules)
    variant = select_variant(parsed, fit, variants)
    lead = _build_lead(raw, parsed, fit, risk, variant)
    return AnalyzedPosting(
        parsed_job=parsed,
        fit=fit,
        risk=risk,
        variant=variant,
        lead=lead,
        findings=_finding_drafts(parsed, fit, risk, variant, rules, variants),
    )


def _build_lead(
    raw: RawSource,
    parsed: ParsedJob,
    fit: FitResult,
    risk: RedFlagResult,
    variant: VariantChoice,
) -> JobLead:
    matched = sorted({term for component in fit.components for term in component.matched_terms})
    return JobLead(
        source=raw.source,
        source_url=raw.source_url,
        role_title=parsed.role_title,
        company=parsed.company,
        location=parsed.location,
        remote_status=parsed.remote_status.value,
        contract_type=parsed.contract_type.value,
        compensation_text=parsed.compensation.text,
        min_hourly_rate=parsed.compensation.min_hourly,
        max_hourly_rate=parsed.compensation.max_hourly,
        annual_salary_min=parsed.compensation.annual_min,
        annual_salary_max=parsed.compensation.annual_max,
        description_raw=parsed.description_raw,
        description_clean=parsed.description_clean,
        fit_score=fit.total,
        fit_grade=fit.grade.value,
        resume_variant=variant.variant_id,
        risk_level=risk.risk_level.value,
        red_flags=risk.red_flags,
        matched_keywords=matched,
        score_breakdown=[component.model_dump(mode="json") for component in fit.components],
    )


def _finding_drafts(
    parsed: ParsedJob,
    fit: FitResult,
    risk: RedFlagResult,
    variant: VariantChoice,
    rules: ScoringRules,
    variants: tuple[ResumeVariant, ...],
) -> tuple[FindingDraft, ...]:
    rules_hash = canonical_json_hash(rules.model_dump(mode="json"))
    variants_hash = canonical_json_hash([item.model_dump(mode="json") for item in variants])
    return (
        FindingDraft(
            kind="job.parsed",
            producer_key="rules.job_parser",
            producer_version="1.0.0",
            payload=parsed.model_dump(mode="json"),
        ),
        FindingDraft(
            kind="job.fit",
            producer_key="rules.fit_score",
            producer_version="1.0.0",
            config_hash=rules_hash,
            payload=fit.model_dump(mode="json"),
        ),
        FindingDraft(
            kind="job.risk",
            producer_key="rules.red_flags",
            producer_version="1.0.0",
            config_hash=rules_hash,
            payload=risk.model_dump(mode="json"),
        ),
        FindingDraft(
            kind="resume.variant",
            producer_key="rules.resume_variant",
            producer_version="1.0.0",
            config_hash=variants_hash,
            payload=variant.model_dump(mode="json"),
        ),
    )
