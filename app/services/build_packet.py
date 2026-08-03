"""Assemble and export a full application packet for an already-scored lead.

`generate_packet` reconstructs the pure `ParsedJob`/`FitResult`/
`RedFlagResult` inputs `app.documents.application_packet.build_packet`
needs from what is actually persisted on the `JobLead` row -- the database
never stores those objects, only their flattened columns -- then hands
them to the same packet builder `import_and_score` composes at import
time.

Two places where an obvious re-derivation would silently disagree with
already-persisted, already-audited data are handled explicitly rather than
left to chance:

- Resume variant: re-parsing `description_raw` and re-running
  `select_variant` reproduces `lead.resume_variant` exactly *as long as*
  the persisted `fit` and the variant config are the same as when the
  variant was chosen. Those can drift apart -- e.g. the lead was rescored
  after `select_variant`'s inputs changed, or the row was edited directly
  -- and the brief's reference `generate_packet` always trusted the fresh
  recomputation, meaning a packet could recommend a resume variant that
  disagrees with the one the tracker list shows and `RESUME_VARIANT_
  SELECTED` already audited. `_resolve_variant_choice` makes the
  *persisted* variant win when the two disagree, since that is the value
  already surfaced to the user and already on the audit trail.
- Recommendation: `JobLead` only persists `risk_level`, never
  `recommendation` -- there is no column for it (see `app.tracker.models`).
  The brief's reference `generate_packet` reconstructed `RedFlagResult`
  with a hardcoded `recommendation=Recommendation.APPLY`, which would
  render "Recommendation: apply" on a packet for a job whose own red-flag
  scan actually said SKIP. `_recommendation_for` mirrors
  `app.scoring.red_flags.detect_red_flags`'s exact risk-level/grade
  branching so the derived recommendation matches what detection would say
  today, without a schema migration this task was not scoped to make.
"""

from pathlib import Path

from app.documents.application_packet import build_packet, export_packet
from app.documents.resume_variant_selector import load_variants, select_variant
from app.domain.enums import Grade, Recommendation, RiskLevel
from app.domain.job import ParsedJob, RawSource
from app.domain.scoring import ComponentScore, FitResult, RedFlagResult
from app.domain.variants import ResumeVariant, VariantChoice
from app.llm.provider import LLMProvider
from app.parsing.job_parser import parse_job
from app.scoring.scoring_rules import load_rules
from app.security.audit_log import AuditLogger, EventType
from app.tracker.models import ApplicationPacketRow, JobLead
from app.tracker.repository import JobRepository


def _recommendation_for(risk_level: RiskLevel, grade: Grade) -> Recommendation:
    """Mirror `app.scoring.red_flags.detect_red_flags`'s recommendation logic.

    Only `risk_level` is persisted on `JobLead`, not `recommendation`
    itself, so it must be re-derived from `risk_level` and `fit_grade`
    rather than assumed to always be APPLY.
    """
    if risk_level is RiskLevel.HIGH:
        return Recommendation.SKIP
    if risk_level is RiskLevel.MEDIUM or grade in (Grade.C, Grade.D):
        return Recommendation.INVESTIGATE
    return Recommendation.APPLY


def _resolve_variant_choice(
    job: ParsedJob,
    fit: FitResult,
    lead: JobLead,
    variants: tuple[ResumeVariant, ...] | list[ResumeVariant],
) -> VariantChoice:
    """Prefer the persisted `lead.resume_variant` when a fresh selection disagrees.

    See the module docstring for why the persisted choice wins.
    """
    recomputed = select_variant(job, fit, variants)
    persisted_id = lead.resume_variant
    if not persisted_id or persisted_id == recomputed.variant_id:
        return recomputed

    persisted = next((v for v in variants if v.id == persisted_id), None)
    if persisted is None:
        return recomputed

    return VariantChoice(
        variant_id=persisted.id,
        variant_name=persisted.name,
        rationale=(
            "Using the resume variant selected when this lead was last "
            f"imported or rescored ({persisted.name}); a fresh selection "
            f"against the current fit score would now pick "
            f"'{recomputed.variant_name}' instead."
        ),
        # `VariantChoice.runner_up` holds a variant *name* by convention --
        # see `select_variant`, which sets it to `ranked[1][2].name` -- not
        # an id, so this must match that convention rather than leak the id.
        runner_up=recomputed.variant_name,
    )


def generate_packet(
    job_id: str,
    repo: JobRepository,
    provider: LLMProvider,
    output_dir: Path,
    include_cover_letter: bool = False,
) -> Path:
    lead = repo.get(job_id)
    if lead is None:
        raise KeyError(f"No job with id {job_id}")

    rules = load_rules()
    job = parse_job(RawSource(source=lead.source, raw_text=lead.description_raw), rules)
    job.company = lead.company
    job.role_title = lead.role_title

    fit = FitResult(
        total=lead.fit_score or 0,
        grade=Grade(lead.fit_grade or "D"),
        components=[ComponentScore.model_validate(c) for c in lead.score_breakdown],
    )
    risk_level = RiskLevel(lead.risk_level or "low")
    flags = RedFlagResult(
        red_flags=lead.red_flags,
        risk_level=risk_level,
        recommendation=_recommendation_for(risk_level, fit.grade),
    )

    variants = load_variants()
    choice = _resolve_variant_choice(job, fit, lead, variants)
    content = build_packet(
        job=job,
        fit=fit,
        variants=variants,
        choice=choice,
        red_flags=flags,
        provider=provider,
        include_cover_letter=include_cover_letter,
    )
    path = export_packet(content, output_dir)

    repo.add_packet(
        ApplicationPacketRow(
            job_lead_id=lead.id,
            resume_variant=choice.variant_id,
            tailored_summary=content.enhancement.suggested_positioning or content.variant.summary,
            recruiter_message=content.recruiter_message,
            cover_letter=content.cover_letter,
            export_path=str(path),
        )
    )
    audit = AuditLogger(repo)
    audit.record(EventType.PACKET_GENERATED, job_lead_id=lead.id, path=str(path))
    audit.record(EventType.MESSAGE_GENERATED, job_lead_id=lead.id)
    return path
