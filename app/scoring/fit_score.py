"""Deterministic, fully-explainable fit scoring for a parsed job posting.

Pure, dependency-free scoring logic: no I/O, no network, no LLM calls, no
persistence. `score_job` always returns exactly six `ComponentScore`s whose
`awarded` values sum to `FitResult.total`, and every component -- even one
awarding zero points -- carries a non-empty `reason` a user can read to
understand why. Missing data is priced (never raises): absent compensation,
unclear work type, and unstated location all score a small non-zero amount
rather than zero or an exception.
"""

from app.domain.enums import ContractType, Grade, RemoteStatus
from app.domain.job import ParsedJob
from app.domain.scoring import ComponentScore, FitResult
from app.scoring.scoring_rules import ScoringRules

_WORK_TYPE_POINTS: dict[ContractType, tuple[int, str]] = {
    ContractType.W2_CONTRACT: (20, "W2 contract"),
    ContractType.INDEPENDENT_1099: (20, "1099 contract"),
    ContractType.CONSULTING: (20, "consulting engagement"),
    ContractType.CONTRACT_TO_HIRE: (20, "contract-to-hire"),
    ContractType.STAFFING_PLACEMENT: (15, "staffing agency placement"),
    ContractType.FULL_TIME: (10, "full-time role"),
    ContractType.UNKNOWN: (5, "work type unclear"),
}


def _score_work_type(job: ParsedJob) -> ComponentScore:
    awarded, reason = _WORK_TYPE_POINTS[job.contract_type]
    return ComponentScore(name="work_type", awarded=awarded, possible=20, reason=reason)


def _score_location(job: ParsedJob, rules: ScoringRules) -> ComponentScore:
    location = (job.location or "").lower()
    tier_1 = any(city in location for city in rules.target_locations["tier_1"])
    tier_2 = any(city in location for city in rules.target_locations["tier_2"])

    if job.remote_status is RemoteStatus.REMOTE:
        return ComponentScore(name="location", awarded=20, possible=20, reason="remote U.S.")
    if job.remote_status is RemoteStatus.HYBRID and tier_1:
        return ComponentScore(
            name="location", awarded=20, possible=20, reason="hybrid in target city"
        )
    if job.remote_status is RemoteStatus.HYBRID and tier_2:
        return ComponentScore(
            name="location", awarded=18, possible=20, reason="hybrid in Atlanta metro"
        )
    if job.remote_status is RemoteStatus.ONSITE and (tier_1 or tier_2):
        return ComponentScore(
            name="location", awarded=15, possible=20, reason="onsite in target city"
        )
    if job.remote_status is RemoteStatus.UNKNOWN:
        return ComponentScore(
            name="location", awarded=10, possible=20, reason="location not stated"
        )
    return ComponentScore(
        name="location", awarded=0, possible=20, reason="outside target geography"
    )


def _score_compensation(job: ParsedJob, rules: ScoringRules) -> ComponentScore:
    comp = job.compensation
    floor = rules.rate_floor

    # `comp.max_hourly or comp.min_hourly` would treat an explicit 0.0 as
    # missing and silently fall back to the other field -- an identical
    # bug was found and fixed in compensation_parser.py. An explicit
    # `is not None` check is required so a real (if unusual) 0.0 value is
    # honored rather than masked by a higher fallback number.
    rate = comp.max_hourly if comp.max_hourly is not None else comp.min_hourly

    if rate is not None:
        if rate >= 70:
            return ComponentScore(
                name="compensation", awarded=15, possible=15, reason=f"${rate:.0f}/hr"
            )
        if rate >= 55:
            return ComponentScore(
                name="compensation", awarded=12, possible=15, reason=f"${rate:.0f}/hr"
            )
        if rate >= floor:
            return ComponentScore(
                name="compensation", awarded=10, possible=15, reason=f"${rate:.0f}/hr"
            )
        return ComponentScore(
            name="compensation",
            awarded=0,
            possible=15,
            reason=f"${rate:.0f}/hr is below the ${floor:.0f} floor",
        )

    annual = comp.annual_max if comp.annual_max is not None else comp.annual_min
    if annual is not None:
        if annual >= floor * 2000:
            return ComponentScore(
                name="compensation",
                awarded=8,
                possible=15,
                reason=f"${annual:,.0f}/yr likely above target",
            )
        return ComponentScore(
            name="compensation",
            awarded=0,
            possible=15,
            reason=f"${annual:,.0f}/yr is below target",
        )

    return ComponentScore(
        name="compensation", awarded=5, possible=15, reason="compensation not listed"
    )


def _score_keyword_category(
    job: ParsedJob, category: str, possible: int, thresholds: list[tuple[int, int, str]]
) -> ComponentScore:
    matched = job.matched_skills.get(category, [])
    count = len(matched)
    for minimum, awarded, label in thresholds:
        if count >= minimum:
            return ComponentScore(
                name=category,
                awarded=awarded,
                possible=possible,
                reason=label,
                matched_terms=matched,
            )
    return ComponentScore(
        name=category, awarded=0, possible=possible, reason="no match", matched_terms=[]
    )


def _score_qa_sdet(job: ParsedJob) -> ComponentScore:
    return _score_keyword_category(
        job,
        "qa_sdet",
        15,
        [(3, 15, "strong direct match"), (2, 10, "partial match"), (1, 5, "weak adjacent match")],
    )


def _score_ai_llm(job: ParsedJob, rules: ScoringRules) -> ComponentScore:
    matched = job.matched_skills.get("ai_llm", [])
    lowered = {term.lower() for term in matched}
    if lowered & set(rules.ai_direct_match):
        awarded, reason = 20, "direct target match"
    elif len(matched) >= 2:
        awarded, reason = 15, "strong related AI implementation match"
    elif lowered & set(rules.ai_general_genai) or len(matched) == 1:
        awarded, reason = 10, "general GenAI role"
    elif lowered & set(rules.ai_general_ml):
        awarded, reason = 5, "general ML role"
    else:
        awarded, reason = 0, "no AI relevance"
    return ComponentScore(
        name="ai_llm", awarded=awarded, possible=20, reason=reason, matched_terms=matched
    )


def _score_fintech_security(job: ParsedJob) -> ComponentScore:
    return _score_keyword_category(
        job,
        "fintech_security",
        10,
        [(3, 10, "strong match"), (2, 7, "moderate match"), (1, 4, "weak match")],
    )


def grade_for(total: int, rules: ScoringRules) -> Grade:
    """Return the grade for `total` points.

    Iterates bands sorted by descending `min` rather than trusting
    `rules.grade_bands` to already be in that order -- the config is data,
    and a reordered or hand-edited YAML file must not silently change which
    band wins at a boundary.
    """
    bands = sorted(rules.grade_bands, key=lambda band: band.min, reverse=True)
    for band in bands:
        if total >= band.min:
            return band.grade
    return Grade.D


def score_job(job: ParsedJob, rules: ScoringRules) -> FitResult:
    components = [
        _score_work_type(job),
        _score_location(job, rules),
        _score_compensation(job, rules),
        _score_qa_sdet(job),
        _score_ai_llm(job, rules),
        _score_fintech_security(job),
    ]
    total = sum(c.awarded for c in components)
    return FitResult(total=total, grade=grade_for(total, rules), components=components)
