import pytest
from pydantic import ValidationError

from app.documents.resume_variant_selector import load_variants, select_variant
from app.domain.enums import Grade
from app.domain.job import ParsedJob
from app.domain.scoring import ComponentScore, FitResult


def make_fit(**component_scores) -> FitResult:
    components = [
        ComponentScore(name=name, awarded=awarded, possible=20, reason="test")
        for name, awarded in component_scores.items()
    ]
    return FitResult(total=sum(component_scores.values()), grade=Grade.B, components=components)


def test_loads_all_five_variants():
    variants = load_variants()
    assert len(variants) == 5
    assert {v.id for v in variants} == {
        "ai_quality", "senior_sdet", "ai_governance", "ai_security", "llmops"
    }


def test_selects_ai_quality_for_llm_evaluation_role():
    job = ParsedJob(
        description_raw="x", description_clean="x",
        matched_skills={
            "ai_llm": ["llm evaluation", "rag", "hallucination"],
            "qa_sdet": ["test automation"],
        },
    )
    choice = select_variant(job, make_fit(ai_llm=20, qa_sdet=10), load_variants())
    assert choice.variant_id == "ai_quality"


def test_selects_senior_sdet_for_playwright_role_with_no_ai():
    job = ParsedJob(
        description_raw="x", description_clean="x",
        matched_skills={"qa_sdet": ["playwright", "cypress", "api testing", "ci/cd"], "ai_llm": []},
    )
    choice = select_variant(job, make_fit(qa_sdet=15, ai_llm=0), load_variants())
    assert choice.variant_id == "senior_sdet"


def test_selects_ai_security_for_prompt_injection_role():
    job = ParsedJob(
        description_raw="x", description_clean="x",
        matched_skills={
            "ai_llm": ["prompt injection", "agentic ai"],
            "fintech_security": ["owasp", "security testing"],
        },
    )
    choice = select_variant(job, make_fit(ai_llm=20, fintech_security=10), load_variants())
    assert choice.variant_id == "ai_security"


def test_choice_includes_rationale_and_runner_up():
    job = ParsedJob(
        description_raw="x", description_clean="x",
        matched_skills={"ai_llm": ["llm evaluation", "rag"]},
    )
    choice = select_variant(job, make_fit(ai_llm=20), load_variants())
    assert choice.rationale
    assert choice.runner_up is not None


def test_selection_is_deterministic_when_scores_tie():
    job = ParsedJob(description_raw="x", description_clean="x", matched_skills={})
    variants = load_variants()
    first = select_variant(job, make_fit(qa_sdet=0), variants)
    second = select_variant(job, make_fit(qa_sdet=0), variants)
    assert first.variant_id == second.variant_id


# --- Additional coverage beyond the brief's floor ---


def test_no_overlap_ties_resolve_to_first_declared_variant():
    """With zero skill overlap for every variant, the tie-break must fall on
    declaration order (ai_quality is first in the YAML), not sort instability."""
    job = ParsedJob(description_raw="x", description_clean="x", matched_skills={})
    choice = select_variant(job, make_fit(), load_variants())
    assert choice.variant_id == "ai_quality"
    assert choice.rationale == "No strong signal match; defaulted to the primary variant."


def test_tie_break_is_stable_across_repeated_loads_and_dict_ordering():
    """Rebuilding matched_skills with different insertion order, and reloading
    variants fresh, must not change the winner -- determinism must not be an
    accident of one particular dict/tuple identity."""
    job_a = ParsedJob(
        description_raw="x", description_clean="x",
        matched_skills={"qa_sdet": ["api testing"], "ai_llm": ["test automation"]},
    )
    job_b = ParsedJob(
        description_raw="x", description_clean="x",
        matched_skills={"ai_llm": ["test automation"], "qa_sdet": ["api testing"]},
    )
    variants = load_variants()
    choice_a = select_variant(job_a, make_fit(qa_sdet=10, ai_llm=10), variants)
    choice_b = select_variant(job_b, make_fit(ai_llm=10, qa_sdet=10), variants)
    assert choice_a.variant_id == choice_b.variant_id


def test_lower_declaration_index_wins_a_genuine_overlap_tie():
    """ai_quality (index 0) and senior_sdet (index 1) both declare
    'test automation' and 'api testing' and 'regression testing' and
    'ci/cd' in skill_emphasis, so a job matching only those terms produces
    an equal raw overlap count for both. ai_quality must win because it is
    declared first."""
    job = ParsedJob(
        description_raw="x", description_clean="x",
        matched_skills={
            "qa_sdet": ["test automation", "api testing", "regression testing", "ci/cd"],
        },
    )
    variants = load_variants()
    by_id = {v.id: v for v in variants}
    shared = set(by_id["ai_quality"].skill_emphasis) & set(by_id["senior_sdet"].skill_emphasis)
    matched = {t.lower() for terms in job.matched_skills.values() for t in terms}
    assert matched <= shared  # sanity: the fixture really is a tie in raw overlap

    choice = select_variant(job, make_fit(qa_sdet=15), variants)
    assert choice.variant_id == "ai_quality"


def test_title_bonus_breaks_a_skill_overlap_tie_without_dominating_it():
    """A matching job title should be able to tip a close overlap contest
    toward the variant whose target_roles it names, but a single 2-point
    title hit must not outweigh a real skill-overlap deficit (each matched
    skill term is worth 10)."""
    job = ParsedJob(
        role_title="Senior SDET",
        description_raw="x", description_clean="x",
        matched_skills={
            "qa_sdet": ["test automation", "api testing", "regression testing", "ci/cd"],
        },
    )
    variants = load_variants()
    choice = select_variant(job, make_fit(qa_sdet=15), variants)
    # Title match for "sdet" (senior_sdet) breaks what would otherwise be a
    # declaration-order tie with ai_quality (see the tie test above).
    assert choice.variant_id == "senior_sdet"


def test_title_bonus_alone_does_not_overturn_a_clear_skill_leader():
    """ai_quality has a 4-skill overlap (40 points) vs. senior_sdet's 0; a
    single title-role hit (+2) for senior_sdet must not flip the outcome."""
    job = ParsedJob(
        role_title="QA Automation Engineer",  # a senior_sdet target_role
        description_raw="x", description_clean="x",
        matched_skills={
            "ai_llm": ["llm evaluation", "rag", "hallucination"],
            "qa_sdet": ["test automation"],
        },
    )
    choice = select_variant(job, make_fit(ai_llm=20, qa_sdet=10), load_variants())
    assert choice.variant_id == "ai_quality"


def test_load_variants_is_cached_and_returns_the_same_tuple_instance():
    """load_variants is @lru_cache'd; repeated default-path calls must return
    the identical tuple object, not just an equal one, or the cache is not
    actually saving the YAML parse."""
    first = load_variants()
    second = load_variants()
    assert first is second


def test_resume_variant_is_frozen():
    """Mirrors ScoringRules: a cached, shared config object must not be
    mutable in place, or one caller's edit corrupts every other caller's view."""
    variants = load_variants()
    with pytest.raises(ValidationError):
        variants[0].id = "mutated"
