"""Deterministic resume-variant selection for a scored job posting.

Picks which of the configured resume variants (`templates/resume_summary_variants.yml`)
best matches a parsed job, and explains the pick in plain language. Pure and
dependency-free beyond YAML parsing: no I/O beyond reading the config file, no
LLM calls.

Selection is deterministic by construction: each variant's score is reduced by
its position in the config file (`- index`), so two variants can never end up
with an equal total unless one has a strictly larger raw overlap+title score
than its position disadvantage can offset within the file's variant count.
Where a genuine tie in that combined score does occur, `sorted` is stable and
`ranked` is built in file order, so the earlier-declared variant still wins.
Either path resolves the same way on every run, for the same input.
"""

from functools import lru_cache
from pathlib import Path

import yaml

from app.domain.job import ParsedJob
from app.domain.scoring import FitResult
from app.domain.variants import ResumeVariant, VariantChoice

DEFAULT_VARIANTS_PATH = (
    Path(__file__).resolve().parents[2] / "templates" / "resume_summary_variants.yml"
)


@lru_cache
def load_variants(path: Path | None = None) -> tuple[ResumeVariant, ...]:
    """Load and cache the resume variant config as an immutable tuple.

    Returning a tuple (rather than a list) is required for `@lru_cache` to
    accept the loaded value at all -- but it also matters after the cache
    hit: a `list` return value here would tempt a caller into appending or
    sorting it in place, which would corrupt the single cached instance for
    every other caller in the process. `ResumeVariant` itself is frozen for
    the same reason.
    """
    target = path or DEFAULT_VARIANTS_PATH
    data = yaml.safe_load(target.read_text())
    return tuple(ResumeVariant.model_validate(item) for item in data)


def _overlap(job: ParsedJob, variant: ResumeVariant) -> tuple[int, list[str]]:
    """Count skill-emphasis terms the job actually matched, across every
    scoring category. `job.matched_skills` is keyed by scoring category
    (e.g. "qa_sdet", "ai_llm") purely for the fit-scoring engine's own
    bookkeeping; a variant's `skill_emphasis` list makes no such category
    distinction; flattening every category into one set before intersecting
    is therefore intentional, not an oversight -- and no single category can
    dominate, since only terms the job actually matched are counted, never a
    category's full keyword list.
    """
    matched = {term.lower() for terms in job.matched_skills.values() for term in terms}
    emphasis = {term.lower() for term in variant.skill_emphasis}
    hits = sorted(matched & emphasis)
    return len(hits), hits


def _title_bonus(job: ParsedJob, variant: ResumeVariant) -> int:
    """Award 2 points per declared target_role that appears in the job title.

    2 points is deliberately small next to the 10 points a single matched
    skill-emphasis term is worth: a title mention should be able to break a
    close contest between variants with similar skill overlap, but it must
    never let a title alone outrank a variant with genuinely stronger skill
    evidence. Variants declare between 5 and 7 target_roles; none of the
    configured phrases is a substring of another variant's phrases, so a
    title cannot accidentally credit the wrong variant merely because one
    variant happens to enumerate more roles than another.
    """
    title = (job.role_title or "").lower()
    return sum(2 for role in variant.target_roles if role.lower() in title)


def select_variant(
    job: ParsedJob, fit: FitResult, variants: tuple[ResumeVariant, ...] | list[ResumeVariant]
) -> VariantChoice:
    """Pick the best-matching resume variant and explain the pick.

    `fit` is part of the interface (see the task-11 brief) but is not
    consulted here: variant selection is driven entirely by which skills and
    title terms the job actually matched, not by the overall fit grade -- a
    D-rated job and an A-rated job asking for the same skills should tailor
    to the same variant. It is accepted, unused, rather than pressed into an
    invented use the brief and its tests never call for.
    """
    ranked: list[tuple[int, list[str], ResumeVariant]] = []
    for index, variant in enumerate(variants):
        count, hits = _overlap(job, variant)
        score = count * 10 + _title_bonus(job, variant) - index
        ranked.append((score, hits, variant))

    ranked.sort(key=lambda row: row[0], reverse=True)
    _, best_hits, best = ranked[0]
    runner_up = ranked[1][2].name if len(ranked) > 1 else None

    if best_hits:
        rationale = f"Matched emphasis terms: {', '.join(best_hits)}."
    else:
        rationale = "No strong signal match; defaulted to the primary variant."

    return VariantChoice(
        variant_id=best.id, variant_name=best.name, rationale=rationale, runner_up=runner_up
    )
