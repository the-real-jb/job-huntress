"""Deterministic, fully-explainable fit scoring for a parsed job posting.

Pure, dependency-free scoring logic: no I/O, no network, no LLM calls, no
persistence. `score_job` always returns exactly six `ComponentScore`s whose
`awarded` values sum to `FitResult.total`, and every component -- even one
awarding zero points -- carries a non-empty `reason` a user can read to
understand why. Missing data is priced (never raises): absent compensation,
unclear work type, and unstated location all score a small non-zero amount
rather than zero or an exception.

Every component's `possible` ceiling is read from `rules.weights`, not
hardcoded, so a hand-edited `scoring_rules.yml` actually changes scoring.
`_component` clamps `awarded` into `[0, possible]` as a safety net: the
per-tier point literals inside each scorer below were chosen to match the
*shipped* weights, and clamping guarantees the "never exceeds possible"
invariant holds even if a future config shrinks a weight below one of
those literals.
"""

from app.domain.enums import ContractType, Grade, RemoteStatus
from app.domain.job import ParsedJob
from app.domain.scoring import ComponentScore, FitResult
from app.scoring.scoring_rules import ScoringRules


def _component(
    name: str,
    awarded: int,
    possible: int,
    reason: str,
    matched_terms: list[str] | None = None,
) -> ComponentScore:
    clamped = max(0, min(awarded, possible))
    return ComponentScore(
        name=name,
        awarded=clamped,
        possible=possible,
        reason=reason,
        matched_terms=matched_terms or [],
    )


_WORK_TYPE_REASONS: dict[ContractType, tuple[int, str]] = {
    ContractType.W2_CONTRACT: (20, "W2 contract"),
    ContractType.INDEPENDENT_1099: (20, "1099 contract"),
    ContractType.CONSULTING: (20, "consulting engagement"),
    ContractType.CONTRACT_TO_HIRE: (20, "contract-to-hire"),
    ContractType.STAFFING_PLACEMENT: (15, "staffing agency placement"),
    ContractType.FULL_TIME: (10, "full-time role"),
    ContractType.UNKNOWN: (5, "work type unclear"),
}


def _score_work_type(job: ParsedJob, rules: ScoringRules) -> ComponentScore:
    awarded, reason = _WORK_TYPE_REASONS[job.contract_type]
    return _component("work_type", awarded, rules.weights["work_type"], reason)


def _score_location(job: ParsedJob, rules: ScoringRules) -> ComponentScore:
    possible = rules.weights["location"]
    location_known = job.location is not None
    location = (job.location or "").lower()
    tier_1 = any(city in location for city in rules.target_locations["tier_1"])
    tier_2 = any(city in location for city in rules.target_locations["tier_2"])

    if job.remote_status is RemoteStatus.REMOTE:
        # Claim only what the code knows: the posting is remote. There is
        # no country/geography check here, so the reason must not imply one.
        return _component("location", possible, possible, "fully remote position")
    if job.remote_status is RemoteStatus.HYBRID and tier_1:
        return _component("location", possible, possible, "hybrid in target city")
    if job.remote_status is RemoteStatus.HYBRID and tier_2:
        return _component("location", 18, possible, "hybrid in Atlanta metro")
    if job.remote_status is RemoteStatus.ONSITE and (tier_1 or tier_2):
        return _component("location", 15, possible, "onsite in target city")

    # From here, neither a target-tier hybrid/onsite match nor full remote
    # applies. What's actually missing -- the location, the remote
    # arrangement, or both -- determines the reason: "location not stated"
    # and "outside target geography" are not interchangeable. The former
    # means we don't know where the job is; the latter means we do and it
    # isn't one of our target cities.
    if job.remote_status is RemoteStatus.UNKNOWN and not location_known:
        return _component("location", 10, possible, "location not stated")
    if job.remote_status is RemoteStatus.UNKNOWN and location_known:
        return _component(
            "location",
            10,
            possible,
            f"remote/hybrid/onsite arrangement not stated (location: {job.location})",
        )
    if not location_known:
        # remote_status is HYBRID or ONSITE (and known) but no city was given.
        return _component(
            "location", 0, possible, f"{job.remote_status.value} role with no location stated"
        )
    return _component("location", 0, possible, "outside target geography")


def _score_compensation(job: ParsedJob, rules: ScoringRules) -> ComponentScore:
    comp = job.compensation
    floor = rules.rate_floor
    possible = rules.weights["compensation"]

    # `comp.max_hourly or comp.min_hourly` would treat an explicit 0.0 as
    # missing and silently fall back to the other field -- an identical
    # bug was found and fixed in compensation_parser.py. An explicit
    # `is not None` check is required so a real (if unusual) 0.0 value is
    # honored rather than masked by a higher fallback number.
    rate = comp.max_hourly if comp.max_hourly is not None else comp.min_hourly

    if rate is not None:
        # The floor is a configured gate, not just another rung on the
        # tier ladder: it must be checked *before* the fixed 70/55 tiers,
        # otherwise a `rate_floor` raised above 55 in config could never
        # actually reject a below-floor rate -- the `rate >= 55` branch
        # would fire first and mask it.
        if rate < floor:
            return _component(
                "compensation",
                0,
                possible,
                f"${rate:.0f}/hr is below the ${floor:.0f} floor",
            )
        if rate >= 70:
            return _component("compensation", possible, possible, f"${rate:.0f}/hr")
        if rate >= 55:
            return _component("compensation", 12, possible, f"${rate:.0f}/hr")
        return _component("compensation", 10, possible, f"${rate:.0f}/hr")

    annual = comp.annual_max if comp.annual_max is not None else comp.annual_min
    if annual is not None:
        if annual >= floor * 2000:
            return _component(
                "compensation", 8, possible, f"${annual:,.0f}/yr likely above target"
            )
        return _component("compensation", 0, possible, f"${annual:,.0f}/yr is below target")

    return _component("compensation", 5, possible, "compensation not listed")


def _score_keyword_category(
    job: ParsedJob,
    category: str,
    rules: ScoringRules,
    thresholds: list[tuple[int, int, str]],
) -> ComponentScore:
    possible = rules.weights[category]
    matched = job.matched_skills.get(category, [])
    count = len(matched)
    for minimum, awarded, label in thresholds:
        if count >= minimum:
            return _component(category, awarded, possible, label, matched)
    return _component(category, 0, possible, "no match", [])


def _score_qa_sdet(job: ParsedJob, rules: ScoringRules) -> ComponentScore:
    return _score_keyword_category(
        job,
        "qa_sdet",
        rules,
        [(3, 15, "strong direct match"), (2, 10, "partial match"), (1, 5, "weak adjacent match")],
    )


def _score_ai_llm(job: ParsedJob, rules: ScoringRules) -> ComponentScore:
    possible = rules.weights["ai_llm"]
    matched = job.matched_skills.get("ai_llm", [])
    lowered = {term.lower() for term in matched}
    direct = set(rules.ai_direct_match)
    genai = set(rules.ai_general_genai)
    general_ml = set(rules.ai_general_ml)

    # A term that is merely "general AI" (a GenAI or ML buzzword) must not
    # count toward the "strong related implementation" tier -- otherwise
    # two generic ML terms alone could buy the 15 points meant for
    # specialized, hands-on AI/LLM work. Excluding the general sets from
    # the count is what makes that tier mean what it says.
    specialised = lowered - genai - general_ml

    if lowered & direct:
        awarded, reason = possible, "direct target match"
    elif len(specialised) >= 2:
        awarded, reason = 15, "strong related AI implementation match"
    elif len(specialised) == 1:
        awarded, reason = 10, "AI-adjacent match"
    elif lowered & genai:
        awarded, reason = 10, "general GenAI role"
    elif lowered & general_ml:
        awarded, reason = 5, "general ML role"
    else:
        awarded, reason = 0, "no AI relevance"
    return _component("ai_llm", awarded, possible, reason, matched)


def _score_fintech_security(job: ParsedJob, rules: ScoringRules) -> ComponentScore:
    return _score_keyword_category(
        job,
        "fintech_security",
        rules,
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
        _score_work_type(job, rules),
        _score_location(job, rules),
        _score_compensation(job, rules),
        _score_qa_sdet(job, rules),
        _score_ai_llm(job, rules),
        _score_fintech_security(job, rules),
    ]
    total = sum(c.awarded for c in components)
    return FitResult(total=total, grade=grade_for(total, rules), components=components)
