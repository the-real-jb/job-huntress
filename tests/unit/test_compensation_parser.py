import pytest

from app.parsing.compensation_parser import parse_compensation


@pytest.mark.parametrize(
    "text,expected_min,expected_max",
    [
        ("Pay: $65/hr", 65.0, 65.0),
        ("$55 - $70 per hour", 55.0, 70.0),
        ("Rate: $80.50/hour W2", 80.5, 80.5),
        ("Compensation: $45–$60/hr", 45.0, 60.0),
    ],
)
def test_parses_hourly_rates(text, expected_min, expected_max):
    comp = parse_compensation(text)
    assert comp.min_hourly == expected_min
    assert comp.max_hourly == expected_max


@pytest.mark.parametrize(
    "text,expected_min,expected_max",
    [
        ("Salary: $120,000 - $150,000 annually", 120000.0, 150000.0),
        ("$130,000 per year", 130000.0, 130000.0),
        ("Base: $95K-$115K", 95000.0, 115000.0),
    ],
)
def test_parses_annual_salaries(text, expected_min, expected_max):
    comp = parse_compensation(text)
    assert comp.annual_min == expected_min
    assert comp.annual_max == expected_max


def test_returns_empty_when_no_compensation_mentioned():
    comp = parse_compensation("We are looking for a great engineer to join our team.")
    assert comp.min_hourly is None
    assert comp.annual_min is None
    assert comp.text is None


def test_captures_matched_text_for_audit():
    comp = parse_compensation("The rate is $65/hr depending on experience.")
    assert comp.text is not None
    assert "65" in comp.text


def test_ignores_bonus_figure_and_finds_real_salary():
    comp = parse_compensation(
        "Sign-on bonus: $15,000. Salary: $120,000 - $150,000 annually."
    )
    assert comp.annual_min == 120000.0
    assert comp.annual_max == 150000.0


def test_ignores_large_non_salary_dollar_amount():
    comp = parse_compensation("$50,000,000 in funding")
    assert comp.annual_min is None
    assert comp.annual_max is None
    assert comp.text is None
