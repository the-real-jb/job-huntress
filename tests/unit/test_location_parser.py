import pytest

from app.parsing.location_parser import parse_location


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Location: Charlotte, NC", "Charlotte, NC"),
        ("Based in Greenville, SC with occasional travel", "Greenville, SC"),
        ("Atlanta, GA (Hybrid)", "Atlanta, GA"),
        ("Fort Mill, SC", "Fort Mill, SC"),
    ],
)
def test_extracts_city_state(text, expected):
    assert parse_location(text) == expected


def test_returns_none_when_no_location():
    assert parse_location("Fully distributed engineering team.") is None


@pytest.mark.parametrize(
    "text",
    [
        "Remote, US",
        "Hybrid, NC",
        "Onsite, GA",
        "Anywhere, USA",
        "Anywhere, US",
    ],
)
def test_does_not_mistake_remote_status_words_for_a_city(text):
    """"City, ST" is only city/state shape, not a semantic guarantee.

    A capitalized word followed by a comma and two uppercase letters also
    matches location fields some postings write like "Remote, US" or
    "Hybrid, NC". These name a work arrangement, not a place, and must not
    be returned as a location. "Anywhere, USA" already fails on shape alone
    (three letters, not two), but is pinned here anyway since it's one of
    the brief's called-out examples.
    """
    assert parse_location(text) is None


def test_real_city_state_not_shadowed_by_denylist():
    """The exclusion list is name-based, not prefix-based, so it must not
    swallow real places that merely start similarly.
    """
    assert parse_location("Remoteville, NC") == "Remoteville, NC"
