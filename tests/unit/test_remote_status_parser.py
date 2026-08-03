import pytest

from app.domain.enums import RemoteStatus
from app.parsing.remote_status_parser import classify_remote_status


@pytest.mark.parametrize(
    "text,expected",
    [
        ("100% remote position, US-based", RemoteStatus.REMOTE),
        ("Fully remote", RemoteStatus.REMOTE),
        ("Hybrid - 3 days onsite in Charlotte", RemoteStatus.HYBRID),
        ("This role is onsite in our Atlanta office", RemoteStatus.ONSITE),
        ("Must relocate to New York", RemoteStatus.ONSITE),
        ("Great opportunity for an engineer", RemoteStatus.UNKNOWN),
    ],
)
def test_classifies_remote_status(text, expected):
    assert classify_remote_status(text) is expected


def test_split_schedule_without_the_word_hybrid_is_still_hybrid():
    """"3 days onsite" implies a hybrid schedule even when the posting never
    writes the word "hybrid" itself.
    """
    text = "3 days onsite per week, remote the rest of the time"
    assert classify_remote_status(text) is RemoteStatus.HYBRID


@pytest.mark.parametrize(
    "text,expected",
    [
        ("No remote work is permitted.", RemoteStatus.UNKNOWN),
        ("This role does not offer remote work.", RemoteStatus.UNKNOWN),
        ("This is not a remote role.", RemoteStatus.UNKNOWN),
        ("100% onsite. No remote.", RemoteStatus.ONSITE),
    ],
)
def test_negated_remote_does_not_classify_as_remote(text, expected):
    """A negation immediately in front of "remote" (within the same
    sentence) must not read as an endorsement of remote work. These four
    phrasings previously all classified as REMOTE.
    """
    assert classify_remote_status(text) is expected


def test_remote_and_onsite_in_unrelated_sentences_favors_remote():
    """When a posting mentions both "remote" and "onsite" in unrelated
    sentences, with no hybrid or split-schedule cue, remote is checked
    first and wins. This is a defensible default rather than a proven
    correct answer, and is pinned here so the tradeoff is explicit and any
    future change to the ordering is a deliberate decision, not an
    accident.
    """
    text = "This remote-first team occasionally gathers onsite for offsites"
    assert classify_remote_status(text) is RemoteStatus.REMOTE
