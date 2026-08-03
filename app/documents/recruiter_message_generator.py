"""Recruiter DM drafting: LLM-first with a deterministic template fallback.

`generate_recruiter_message` never lets `LLMUnavailable` escape to its
caller -- every provider failure (no API key configured, timeout, refusal,
malformed response) is caught here and routed to `templates/recruiter_dm.md`,
which is written to render a complete, sendable draft on its own, even for a
job with no `company`, no `role_title`, and no matched terms. That fallback
path is what keeps the core loop working with zero LLM configuration.

Nothing here sends anything: this returns a string for a human to review
and send manually.
"""

from app.documents.templates import TEMPLATE_ENV
from app.domain.job import ParsedJob
from app.domain.scoring import FitResult
from app.domain.variants import ResumeVariant
from app.llm.prompts import recruiter_message_prompt
from app.llm.provider import LLMProvider, LLMUnavailable


def top_matches(fit: FitResult, limit: int = 3) -> list[str]:
    """Return up to `limit` matched terms, highest-scoring component first.

    `fit.components` is always built by `score_job` in a fixed category
    order (work_type, location, compensation, qa_sdet, ai_llm,
    fintech_security -- see app/scoring/fit_score.py), and `sorted` is a
    stable sort, so two components with equal `awarded` keep that fixed
    relative order rather than falling back to an unstable one (e.g. a
    `set`-based dedupe would risk this via hash-order). The result is
    deterministic across repeated calls with the same `fit`, not merely
    correct for one call.

    `limit` is respected exactly: the inner loop returns the moment `terms`
    reaches `limit`, so a component with more matched terms than remaining
    room never overshoots it.
    """
    ranked = sorted(fit.components, key=lambda c: c.awarded, reverse=True)
    terms: list[str] = []
    for component in ranked:
        for term in component.matched_terms:
            if term not in terms:
                terms.append(term)
            if len(terms) == limit:
                return terms
    return terms


def generate_recruiter_message(
    job: ParsedJob, fit: FitResult, variant: ResumeVariant, provider: LLMProvider
) -> str:
    """Draft a recruiter DM, preferring the LLM and falling back to the
    template.

    `variant` is part of the interface but is not consulted here: the
    recruiter DM is short and generic by design, and resume-variant-specific
    tailoring belongs to the cover letter, not this message. It is accepted,
    unused, rather than pressed into an invented use the brief and its tests
    never call for.
    """
    matches = top_matches(fit)
    try:
        return provider.complete_text(recruiter_message_prompt(job, matches)).strip()
    except LLMUnavailable:
        template = TEMPLATE_ENV.get_template("recruiter_dm.md")
        return template.render(
            role_title=job.role_title,
            company=job.company,
            top_matches=matches,
        ).strip()
