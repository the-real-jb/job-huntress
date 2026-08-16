"""Unit tests for `app.parsing.alert_card_splitter`.

Pure-function tests -- no email fixtures, no I/O -- covering each of the
four recognized "card" shapes, the reject cases that must survive intact,
and `strip_trailing_noise`'s narrower job of cleaning a value already
known to be a company candidate.

`_is_noise` here stands in for the board-aware callback `app.ingest.
email_alerts._noise_check` builds for a real posting: it layers a fixed
"greenhouse" board name on top of `is_location_or_work_mode`, exactly the
shape a real `is_noise` has, without needing `normalize_source` or a real
URL.
"""

from app.parsing.alert_card_splitter import (
    is_location_or_work_mode,
    split_title_and_company,
    strip_trailing_noise,
)

_BOARDS = frozenset({"greenhouse"})


def _is_noise(segment: str) -> bool:
    if is_location_or_work_mode(segment):
        return True
    return segment.strip().lower() in _BOARDS


# --- The four recognized shapes ------------------------------------------


def test_title_dash_company_dash_source_drops_the_board_name():
    title, company = split_title_and_company(
        "AI Governance Consultant - Meridian Financial - Greenhouse", is_noise=_is_noise
    )
    assert title == "AI Governance Consultant"
    assert company == "Meridian Financial"


def test_title_emdash_company_emdash_city_state_drops_the_location():
    title, company = split_title_and_company(
        "Senior AI Quality Engineer — Meridian Financial — Charlotte, NC", is_noise=_is_noise
    )
    assert title == "Senior AI Quality Engineer"
    assert company == "Meridian Financial"


def test_title_at_company():
    title, company = split_title_and_company(
        "Software Engineer at Acme Corp", is_noise=_is_noise
    )
    assert title == "Software Engineer"
    assert company == "Acme Corp"


def test_title_at_company_with_a_trailing_location_on_the_company_side():
    """The compound form a real posting can produce: an "at" shape whose
    company half also carries a trailing "- City, ST".
    """
    title, company = split_title_and_company(
        "Senior SDET at Vertex Systems - Charlotte, NC", is_noise=_is_noise
    )
    assert title == "Senior SDET"
    assert company == "Vertex Systems"


def test_company_colon_title():
    title, company = split_title_and_company(
        "Acme Corp: Senior Software Engineer", is_noise=_is_noise
    )
    assert title == "Senior Software Engineer"
    assert company == "Acme Corp"


# --- Reject cases: a title that legitimately contains a separator --------


def test_hyphen_separated_title_with_no_recognized_tail_is_untouched():
    title, company = split_title_and_company("Engineer - Platform", is_noise=_is_noise)
    assert title == "Engineer - Platform"
    assert company is None


def test_comma_separated_title_is_untouched():
    """A bare comma is not even a recognized card separator."""
    title, company = split_title_and_company("Manager, Data", is_noise=_is_noise)
    assert title == "Manager, Data"
    assert company is None


def test_at_shape_with_a_lowercase_non_company_tail_is_rejected():
    title, company = split_title_and_company("Engineer at large", is_noise=_is_noise)
    assert title == "Engineer at large"
    assert company is None


def test_colon_shape_is_not_confused_with_a_role_label():
    """"Role:" is job_parser's own label prefix, not a company -- reusing
    `_ROLE_LABEL_PREFIX` (rather than a second label list) is what makes
    this rejection work.
    """
    title, company = split_title_and_company("Role: Senior Engineer", is_noise=_is_noise)
    assert title == "Role: Senior Engineer"
    assert company is None


# --- Ambiguous multi-segment case: leave company None, title unmangled ---


def test_more_than_one_unrecognized_middle_segment_is_left_fully_alone():
    text = "Senior Engineer - Something Else - Another Thing - Charlotte, NC"
    title, company = split_title_and_company(text, is_noise=_is_noise)
    assert title == text
    assert company is None


# --- Trailing-noise stripping on an already-isolated company candidate ---


def test_strip_trailing_noise_drops_a_recognized_location():
    assert strip_trailing_noise("Meridian Financial — Charlotte, NC", is_noise=_is_noise) == (
        "Meridian Financial"
    )


def test_strip_trailing_noise_drops_a_recognized_board_name():
    assert strip_trailing_noise("Meridian Financial - Greenhouse", is_noise=_is_noise) == (
        "Meridian Financial"
    )


def test_strip_trailing_noise_leaves_an_unrecognized_tail_unchanged():
    assert strip_trailing_noise("Vertex Systems", is_noise=_is_noise) == "Vertex Systems"


def test_strip_trailing_noise_leaves_an_ambiguous_multi_segment_value_unchanged():
    text = "Vertex Systems - Something Else - Charlotte, NC"
    assert strip_trailing_noise(text, is_noise=_is_noise) == text
