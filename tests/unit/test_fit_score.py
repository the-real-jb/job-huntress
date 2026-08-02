from app.domain.enums import ContractType, Grade, RemoteStatus
from app.domain.job import Compensation, ParsedJob
from app.domain.scoring import ComponentScore
from app.scoring.fit_score import grade_for, score_job
from app.scoring.scoring_rules import GradeBand, ScoringRules, load_rules


def make_job(**overrides) -> ParsedJob:
    defaults = dict(description_raw="x", description_clean="x")
    defaults.update(overrides)
    return ParsedJob(**defaults)


def test_total_equals_sum_of_components_and_never_exceeds_100():
    rules = load_rules()
    job = make_job(
        contract_type=ContractType.W2_CONTRACT,
        remote_status=RemoteStatus.REMOTE,
        compensation=Compensation(min_hourly=75.0),
        matched_skills={
            "qa_sdet": ["playwright", "api testing", "ci/cd"],
            "ai_llm": ["llm evaluation", "rag"],
            "fintech_security": ["fintech", "observability"],
        },
    )
    result = score_job(job, rules)
    assert result.total == sum(c.awarded for c in result.components)
    assert 0 <= result.total <= 100
    assert len(result.components) == 6


def test_scoring_is_deterministic():
    rules = load_rules()
    job = make_job(remote_status=RemoteStatus.REMOTE)
    assert score_job(job, rules).total == score_job(job, rules).total


def test_every_component_carries_a_reason():
    rules = load_rules()
    result = score_job(make_job(), rules)
    assert all(c.reason for c in result.components)


def test_remote_us_scores_full_location_points():
    rules = load_rules()
    result = score_job(make_job(remote_status=RemoteStatus.REMOTE), rules)
    location = next(c for c in result.components if c.name == "location")
    assert location.awarded == 20


def test_hybrid_in_target_city_scores_full_location_points():
    rules = load_rules()
    job = make_job(remote_status=RemoteStatus.HYBRID, location="Charlotte, NC")
    location = next(c for c in score_job(job, rules).components if c.name == "location")
    assert location.awarded == 20


def test_hybrid_atlanta_scores_18():
    rules = load_rules()
    job = make_job(remote_status=RemoteStatus.HYBRID, location="Atlanta, GA")
    location = next(c for c in score_job(job, rules).components if c.name == "location")
    assert location.awarded == 18


def test_missing_compensation_scores_five_not_zero():
    rules = load_rules()
    comp = next(c for c in score_job(make_job(), rules).components if c.name == "compensation")
    assert comp.awarded == 5
    assert "not listed" in comp.reason.lower()


def test_below_rate_floor_scores_zero_compensation():
    rules = load_rules()
    job = make_job(compensation=Compensation(min_hourly=30.0))
    comp = next(c for c in score_job(job, rules).components if c.name == "compensation")
    assert comp.awarded == 0


def test_component_lists_the_terms_that_earned_the_points():
    rules = load_rules()
    job = make_job(matched_skills={"qa_sdet": ["playwright", "cypress", "ci/cd"]})
    qa = next(c for c in score_job(job, rules).components if c.name == "qa_sdet")
    assert "playwright" in qa.matched_terms


def test_grade_bands():
    rules = load_rules()
    assert grade_for(92, rules) is Grade.A
    assert grade_for(85, rules) is Grade.A
    assert grade_for(84, rules) is Grade.B
    assert grade_for(70, rules) is Grade.B
    assert grade_for(69, rules) is Grade.C
    assert grade_for(55, rules) is Grade.C
    assert grade_for(54, rules) is Grade.D
    assert grade_for(0, rules) is Grade.D


# --- Additional boundary and falsy-zero tests beyond the brief ---


def test_grade_for_does_not_assume_band_ordering():
    """grade_for must select the correct band even if grade_bands is not
    supplied in descending-min order -- it must look up the max qualifying
    band rather than trust config ordering."""
    rules = load_rules()
    shuffled = rules.model_copy(
        update={
            "grade_bands": [
                GradeBand(grade=Grade.C, min=55, action="Monitor"),
                GradeBand(grade=Grade.D, min=0, action="Skip"),
                GradeBand(grade=Grade.A, min=85, action="Apply now"),
                GradeBand(grade=Grade.B, min=70, action="Worth outreach"),
            ]
        }
    )
    assert grade_for(92, shuffled) is Grade.A
    assert grade_for(85, shuffled) is Grade.A
    assert grade_for(84, shuffled) is Grade.B
    assert grade_for(70, shuffled) is Grade.B
    assert grade_for(69, shuffled) is Grade.C
    assert grade_for(55, shuffled) is Grade.C
    assert grade_for(54, shuffled) is Grade.D
    assert grade_for(0, shuffled) is Grade.D


def test_compensation_falsy_zero_max_hourly_does_not_fall_back_to_min():
    """A max_hourly of 0.0 is a real (if odd) value, not a missing one --
    `comp.max_hourly or comp.min_hourly` would wrongly treat 0.0 as falsy
    and silently substitute min_hourly, hiding a below-floor rate behind a
    much higher fallback number."""
    rules = load_rules()
    job = make_job(compensation=Compensation(min_hourly=90.0, max_hourly=0.0))
    comp = next(c for c in score_job(job, rules).components if c.name == "compensation")
    assert comp.awarded == 0
    assert "$0" in comp.reason


def test_compensation_falsy_zero_annual_max_does_not_fall_back_to_min():
    rules = load_rules()
    job = make_job(compensation=Compensation(annual_min=95000.0, annual_max=0.0))
    comp = next(c for c in score_job(job, rules).components if c.name == "compensation")
    assert comp.awarded == 0
    assert "$0" in comp.reason


def test_compensation_rate_at_exact_floor_scores_ten():
    rules = load_rules()
    job = make_job(compensation=Compensation(min_hourly=40.0))
    comp = next(c for c in score_job(job, rules).components if c.name == "compensation")
    assert comp.awarded == 10


def test_compensation_rate_just_below_floor_scores_zero():
    rules = load_rules()
    job = make_job(compensation=Compensation(min_hourly=39.99))
    comp = next(c for c in score_job(job, rules).components if c.name == "compensation")
    assert comp.awarded == 0


def test_compensation_rate_at_55_scores_twelve():
    rules = load_rules()
    job = make_job(compensation=Compensation(min_hourly=55.0))
    comp = next(c for c in score_job(job, rules).components if c.name == "compensation")
    assert comp.awarded == 12


def test_compensation_rate_just_below_55_scores_ten():
    rules = load_rules()
    job = make_job(compensation=Compensation(min_hourly=54.99))
    comp = next(c for c in score_job(job, rules).components if c.name == "compensation")
    assert comp.awarded == 10


def test_compensation_rate_at_70_scores_fifteen():
    rules = load_rules()
    job = make_job(compensation=Compensation(min_hourly=70.0))
    comp = next(c for c in score_job(job, rules).components if c.name == "compensation")
    assert comp.awarded == 15


def test_compensation_rate_just_below_70_scores_twelve():
    rules = load_rules()
    job = make_job(compensation=Compensation(min_hourly=69.99))
    comp = next(c for c in score_job(job, rules).components if c.name == "compensation")
    assert comp.awarded == 12


def test_qa_sdet_keyword_thresholds_at_exact_counts():
    rules = load_rules()

    zero = score_job(make_job(matched_skills={"qa_sdet": []}), rules)
    one = score_job(make_job(matched_skills={"qa_sdet": ["playwright"]}), rules)
    two = score_job(make_job(matched_skills={"qa_sdet": ["playwright", "cypress"]}), rules)
    three = score_job(
        make_job(matched_skills={"qa_sdet": ["playwright", "cypress", "selenium"]}), rules
    )

    def qa(result):
        return next(c for c in result.components if c.name == "qa_sdet")

    assert qa(zero).awarded == 0
    assert qa(one).awarded == 5
    assert qa(two).awarded == 10
    assert qa(three).awarded == 15


def test_fintech_security_keyword_thresholds_at_exact_counts():
    rules = load_rules()

    one = score_job(make_job(matched_skills={"fintech_security": ["fintech"]}), rules)
    two = score_job(
        make_job(matched_skills={"fintech_security": ["fintech", "compliance"]}), rules
    )
    three = score_job(
        make_job(
            matched_skills={"fintech_security": ["fintech", "compliance", "audit evidence"]}
        ),
        rules,
    )

    def fs(result):
        return next(c for c in result.components if c.name == "fintech_security")

    assert fs(one).awarded == 4
    assert fs(two).awarded == 7
    assert fs(three).awarded == 10


def test_ai_llm_direct_match_scores_twenty():
    rules = load_rules()
    job = make_job(matched_skills={"ai_llm": ["llm evaluation"]})
    ai = next(c for c in score_job(job, rules).components if c.name == "ai_llm")
    assert ai.awarded == 20


def test_ai_llm_two_related_terms_without_direct_match_scores_fifteen():
    rules = load_rules()
    job = make_job(matched_skills={"ai_llm": ["langchain", "langgraph"]})
    ai = next(c for c in score_job(job, rules).components if c.name == "ai_llm")
    assert ai.awarded == 15


def test_ai_llm_no_match_scores_zero():
    rules = load_rules()
    job = make_job(matched_skills={"ai_llm": []})
    ai = next(c for c in score_job(job, rules).components if c.name == "ai_llm")
    assert ai.awarded == 0


def test_onsite_in_target_city_scores_fifteen():
    rules = load_rules()
    job = make_job(remote_status=RemoteStatus.ONSITE, location="Charlotte, NC")
    location = next(c for c in score_job(job, rules).components if c.name == "location")
    assert location.awarded == 15


def test_unstated_location_scores_ten():
    rules = load_rules()
    job = make_job(remote_status=RemoteStatus.UNKNOWN, location=None)
    location = next(c for c in score_job(job, rules).components if c.name == "location")
    assert location.awarded == 10


def test_onsite_outside_target_geography_scores_zero():
    rules = load_rules()
    job = make_job(remote_status=RemoteStatus.ONSITE, location="Boise, ID")
    location = next(c for c in score_job(job, rules).components if c.name == "location")
    assert location.awarded == 0


def test_unclear_work_type_scores_five():
    rules = load_rules()
    job = make_job(contract_type=ContractType.UNKNOWN)
    work_type = next(c for c in score_job(job, rules).components if c.name == "work_type")
    assert work_type.awarded == 5


def test_full_time_scores_ten():
    rules = load_rules()
    job = make_job(contract_type=ContractType.FULL_TIME)
    work_type = next(c for c in score_job(job, rules).components if c.name == "work_type")
    assert work_type.awarded == 10


def test_completely_empty_job_scores_without_raising():
    rules = load_rules()
    result = score_job(make_job(), rules)
    assert result.total == sum(c.awarded for c in result.components)
    for component in result.components:
        assert isinstance(component, ComponentScore)
        assert 0 <= component.awarded <= component.possible
        assert component.reason


def test_no_component_exceeds_its_possible_across_a_maximal_job():
    rules = load_rules()
    job = make_job(
        contract_type=ContractType.W2_CONTRACT,
        remote_status=RemoteStatus.REMOTE,
        compensation=Compensation(min_hourly=200.0),
        matched_skills={
            "qa_sdet": ["playwright", "cypress", "selenium", "postman"],
            "ai_llm": ["llm evaluation", "rag", "prompt injection"],
            "fintech_security": ["fintech", "compliance", "audit evidence", "soc 2"],
        },
    )
    result = score_job(job, rules)
    for component in result.components:
        assert component.awarded <= component.possible


def test_scoring_rules_is_frozen_scoringrules_type() -> None:
    rules = load_rules()
    assert isinstance(rules, ScoringRules)
