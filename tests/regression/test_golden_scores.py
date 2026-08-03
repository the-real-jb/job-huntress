import json
from pathlib import Path

import pytest

from app.documents.resume_variant_selector import load_variants, select_variant
from app.domain.job import RawSource
from app.parsing.job_parser import parse_job
from app.scoring.fit_score import score_job
from app.scoring.red_flags import detect_red_flags
from app.scoring.scoring_rules import load_rules

FIXTURES = Path(__file__).parent.parent / "fixtures" / "jobs"
EXPECTED_PATH = Path(__file__).parent.parent / "fixtures" / "expected_scores.json"
EXPECTED = json.loads(EXPECTED_PATH.read_text())


def evaluate(name: str):
    rules = load_rules()
    job = parse_job(RawSource(source="fixture", raw_text=(FIXTURES / name).read_text()), rules)
    fit = score_job(job, rules)
    return job, fit, rules


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_fixture_earns_its_expected_grade(name):
    _, fit, _ = evaluate(name)
    assert fit.grade.value in EXPECTED[name]["allowed_grades"], (
        f"{name} scored {fit.total} (grade {fit.grade.value}); "
        f"expected one of {EXPECTED[name]['allowed_grades']}"
    )


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_fixture_matches_its_exact_pinned_score(name):
    """`allowed_grades` alone lets a component swing by up to ~15 points
    without failing the suite -- exactly how the negated-remote bug in
    `remote_status_parser` shipped `out_of_location.txt` with a wrong
    location component and a false "fully remote position" reason while
    every test here stayed green. Pinning the exact total and each
    component's `awarded` value closes that gap.
    """
    _, fit, _ = evaluate(name)
    expected = EXPECTED[name]
    assert fit.total == expected["total"], (
        f"{name} scored {fit.total}; expected exactly {expected['total']}"
    )
    actual_components = {c.name: c.awarded for c in fit.components}
    assert actual_components == expected["components"], (
        f"{name} component breakdown {actual_components} != {expected['components']}"
    )


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_fixture_score_is_stable_across_runs(name):
    _, first, _ = evaluate(name)
    _, second, _ = evaluate(name)
    assert first.total == second.total


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_every_fixture_produces_a_full_explanation(name):
    _, fit, _ = evaluate(name)
    assert len(fit.components) == 6
    assert all(c.reason for c in fit.components)
    assert fit.total == sum(c.awarded for c in fit.components)


def test_spam_posting_is_high_risk():
    job, fit, rules = evaluate("low_quality_spam.txt")
    result = detect_red_flags(job, fit, rules)
    assert result.risk_level.value == "high"
    assert result.recommendation.value == "skip"


def test_underpaid_role_is_flagged():
    job, fit, rules = evaluate("underpaid_role.txt")
    assert any("below" in flag.lower() for flag in detect_red_flags(job, fit, rules).red_flags)


@pytest.mark.parametrize("name,expected_variant", [
    ("ai_qa_engineer.txt", "ai_quality"),
    ("senior_sdet.txt", "senior_sdet"),
    ("agentic_ai_security_consultant.txt", "ai_security"),
    ("ai_governance_consultant.txt", "ai_governance"),
])
def test_variant_recommendation_matches_expectation(name, expected_variant):
    job, fit, _ = evaluate(name)
    assert select_variant(job, fit, load_variants()).variant_id == expected_variant
