import pytest

from app.domain.enums import ContractType
from app.parsing.contract_type_parser import classify_contract_type


@pytest.mark.parametrize(
    "text,expected",
    [
        ("This is a W2 contract position", ContractType.W2_CONTRACT),
        ("1099 independent contractor", ContractType.INDEPENDENT_1099),
        ("Contract-to-hire opportunity", ContractType.CONTRACT_TO_HIRE),
        ("6 month consulting engagement", ContractType.CONSULTING),
        ("Placed through our staffing agency", ContractType.STAFFING_PLACEMENT),
        ("Full-time permanent role with benefits", ContractType.FULL_TIME),
        ("Join our growing team", ContractType.UNKNOWN),
    ],
)
def test_classifies_contract_type(text, expected):
    assert classify_contract_type(text) is expected


def test_contract_to_hire_wins_over_bare_contract():
    assert classify_contract_type("contract to hire, W2 contract") is ContractType.CONTRACT_TO_HIRE


def test_explicit_full_time_wins_over_generic_staffing_phrasing():
    """"Our client is seeking" is generic recruiter/staffing-agency phrasing
    that says nothing on its own about employment type: agencies place both
    contractors and permanent full-time hires. When the posting also states
    explicit employment terms ("full-time permanent"), that explicit signal
    must win over the broad staffing phrase, so a genuine full-time role
    routed through a recruiter isn't misclassified as a temp/contract
    staffing placement.
    """
    text = "Our client is seeking a full-time permanent engineer."
    assert classify_contract_type(text) is ContractType.FULL_TIME


def test_generic_staffing_phrasing_without_other_signal_is_staffing_placement():
    """Without any explicit employment-type language, the broad "our client
    is seeking" phrase is still the best available signal and should
    resolve to STAFFING_PLACEMENT rather than UNKNOWN.
    """
    text = "Our client is seeking a talented software engineer."
    assert classify_contract_type(text) is ContractType.STAFFING_PLACEMENT


def test_fte_matches_as_standalone_token():
    assert classify_contract_type("This is a 1.0 FTE position") is ContractType.FULL_TIME


def test_fte_does_not_match_as_substring_of_unrelated_word():
    """Regression guard for the `fte` token: it must not fire merely
    because the three letters "f", "t", "e" happen to appear consecutively
    inside an unrelated word (e.g. "shifted").
    """
    text = "We shifted our tooling last quarter and joined a growing team"
    assert classify_contract_type(text) is ContractType.UNKNOWN


def test_hyphenated_w2_form_is_recognized():
    assert classify_contract_type("You will be paid as a W-2 employee") is ContractType.W2_CONTRACT


def test_w2_token_does_not_match_unrelated_w2_substring():
    """Regression guard: `\\bw-?2\\b` must not fire on strings that merely
    contain the two characters "w" and "2" adjacent to each other without
    both being a standalone token, e.g. a URL or an unrelated alphanumeric
    code.
    """
    text = "Visit www2.example.com for more information about our growing team"
    assert classify_contract_type(text) is ContractType.UNKNOWN
