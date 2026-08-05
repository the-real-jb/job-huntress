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
from app.domain.scoring import ComponentScore, FitResult
from app.domain.variants import ResumeVariant
from app.llm.prompts import recruiter_message_prompt
from app.llm.provider import LLMProvider, LLMUnavailable
from app.scoring.scoring_rules import ScoringRules, load_rules


def _by_capability_first(component: ComponentScore, direct_match: frozenset[str]) -> list[str]:
    """Reorder `component.matched_terms` so terms that read as capabilities
    come before bare product/library names.

    `matched_terms` arrives alphabetical (see `extract_skills`), which is
    an accident of implementation, not a ranking -- it puts a library name
    like "deepeval" ahead of a genuine capability like "hallucination"
    just because "d" sorts before "h". `direct_match` (typically
    `ScoringRules.ai_direct_match`, the config's own "this is a strong
    signal" list) is reused here rather than a hand-maintained stopword
    list of vendor names: a term already judged a *direct* target-fit
    match by the scoring engine is exactly the kind of term a person would
    cite as a reason a role stood out, and a term absent from every tier
    (a bare tool name like "deepeval" or "promptfoo") is not. `sorted` is
    stable, so terms within the same tier keep their original (alphabetical)
    relative order -- the reordering is deterministic across repeated calls
    with the same inputs, not merely correct for one call.
    """
    return sorted(component.matched_terms, key=lambda term: term.lower() not in direct_match)


def top_matches(
    fit: FitResult, rules: ScoringRules | None = None, limit: int = 3
) -> list[str]:
    """Return up to `limit` matched terms, highest-scoring component first.

    `fit.components` is always built by `score_job` in a fixed category
    order (work_type, location, compensation, qa_sdet, ai_llm,
    fintech_security -- see app/scoring/fit_score.py), and `sorted` is a
    stable sort, so two components with equal `awarded` keep that fixed
    relative order rather than falling back to an unstable one (e.g. a
    `set`-based dedupe would risk this via hash-order). The result is
    deterministic across repeated calls with the same `fit`, not merely
    correct for one call.

    Within a single component, terms are reordered to favor capabilities
    over bare product names (see `_by_capability_first`) using `rules.
    ai_direct_match` when `rules` is supplied; `rules=None` (e.g. a caller
    testing pure ranking/limit behavior in isolation) leaves each
    component's terms in their original order.

    `limit` is respected exactly: the inner loop returns the moment `terms`
    reaches `limit`, so a component with more matched terms than remaining
    room never overshoots it.
    """
    direct_match = frozenset(t.lower() for t in rules.ai_direct_match) if rules else frozenset()
    ranked = sorted(fit.components, key=lambda c: c.awarded, reverse=True)
    terms: list[str] = []
    for component in ranked:
        for term in _by_capability_first(component, direct_match):
            if term not in terms:
                terms.append(term)
            if len(terms) == limit:
                return terms
    return terms


def generate_recruiter_message(
    job: ParsedJob,
    fit: FitResult,
    variant: ResumeVariant,
    provider: LLMProvider,
    rules: ScoringRules | None = None,
) -> str:
    """Draft a recruiter DM, preferring the LLM and falling back to the
    template.

    `variant` is part of the interface but is not consulted here: the
    recruiter DM is short and generic by design, and resume-variant-specific
    tailoring belongs to the cover letter, not this message. It is accepted,
    unused, rather than pressed into an invented use the brief and its tests
    never call for.

    `rules` defaults to the real, on-disk `scoring_rules.yml` (via
    `load_rules`, itself `lru_cache`d) when the caller does not supply one
    -- mirroring how `app.documents.resume_variant_selector` independently
    loads its own config default rather than requiring every caller to
    thread it through. This is a local config read, not network or LLM
    I/O, so it holds under the no-API-key guarantee this module already
    makes.
    """
    matches = top_matches(fit, rules=rules if rules is not None else load_rules())
    try:
        return provider.complete_text(recruiter_message_prompt(job, matches)).strip()
    except LLMUnavailable:
        template = TEMPLATE_ENV.get_template("recruiter_dm.md")
        return template.render(
            role_title=job.role_title,
            company=job.company,
            top_matches=matches,
        ).strip()
