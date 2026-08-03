import pytest
from pydantic import ValidationError

from app.scoring.scoring_rules import load_rules


def test_weights_sum_to_100():
    rules = load_rules()
    assert sum(rules.weights.values()) == 100


def test_keyword_categories_present_and_lowercase():
    rules = load_rules()
    assert {"qa_sdet", "ai_llm", "fintech_security"} <= set(rules.keywords)
    for terms in rules.keywords.values():
        assert all(t == t.lower() for t in terms)


def test_grade_bands_descend_and_cover_zero():
    rules = load_rules()
    mins = [b.min for b in rules.grade_bands]
    assert mins == sorted(mins, reverse=True)
    assert mins[-1] == 0


def test_scoring_rules_frozen():
    rules = load_rules()
    with pytest.raises(ValidationError):
        rules.rate_floor = 50.0
