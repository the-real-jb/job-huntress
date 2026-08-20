import json
from datetime import UTC, datetime
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from app.security.posting_sanitizer import (
    MAX_POSTING_TEXT_BYTES,
    QuarantinedPosting,
    sanitize_posting,
)
from app.sources.contracts import DiscoveredPosting

FETCHED_AT = datetime(2026, 8, 16, 12, tzinfo=UTC)


def posting(**overrides: object) -> DiscoveredPosting:
    values: dict[str, object] = {
        "external_id": "job-1",
        "canonical_url": "https://jobs.example/1",
        "raw_text": "QA Engineer",
        "raw_payload": {},
        "fetched_at": FETCHED_AT,
    }
    values.update(overrides)
    return DiscoveredPosting.model_validate(values)


def test_sanitizer_drops_tracking_and_secrets_and_redacts_contact_pii() -> None:
    item = posting(
        canonical_url="https://JOBS.example/1?utm_source=x&token=secret&lang=en#apply",
        direct_url="https://jobs.example/apply?b=2&utm_medium=email&a=1",
        title="Contact recruiter@example.com",
        raw_text="Email recruiter@example.com or call 864-555-1234",
        raw_payload={
            "department": {"name": "QA", "contact": "recruiter@example.com"},
            "email": "recruiter@example.com",
        },
    )

    result = sanitize_posting(item, retained_fields=frozenset({"department"}))

    assert result.canonical_url == "https://jobs.example/1?lang=en"
    assert result.direct_url == "https://jobs.example/apply?a=1&b=2"
    assert result.title == "Contact [EMAIL]"
    assert result.redacted_text == "Email [EMAIL] or call [PHONE]"
    assert result.sanitized_payload == {"department": {"contact": "[EMAIL]", "name": "QA"}}
    assert "recruiter@example.com" not in result.model_dump_json()


@pytest.mark.parametrize(
    ("text", "payload"),
    [
        ("Authorization: Bearer actual-secret", {}),
        ("api_key=actual-secret", {}),
        ("-----BEGIN PRIVATE KEY-----", {}),
        ("ordinary posting", {"nested": {"accessToken": "actual-secret"}}),
    ],
)
def test_sanitizer_quarantines_secret_material_before_persistence(
    text: str, payload: dict[str, object]
) -> None:
    with pytest.raises(QuarantinedPosting) as caught:
        sanitize_posting(
            posting(raw_text=text, raw_payload=payload), retained_fields=frozenset()
        )

    assert "actual-secret" not in str(caught.value)
    assert caught.value.code == "secret_material"
    assert caught.value.external_id_hash


def test_quarantine_message_never_includes_unvalidated_external_id() -> None:
    unsafe_identity = "Authorization: Bearer identity-secret"

    with pytest.raises(QuarantinedPosting) as caught:
        sanitize_posting(
            posting(external_id=unsafe_identity, raw_text="api_key=actual-secret"),
            retained_fields=frozenset(),
        )

    assert str(caught.value) == "unsafe_identity"
    assert caught.value.code == "unsafe_identity"
    assert unsafe_identity not in str(caught.value)
    assert not hasattr(caught.value, "external_id")


def test_posting_text_limit_accepts_exact_boundary_and_quarantines_one_more_byte() -> None:
    accepted = sanitize_posting(
        posting(raw_text="x" * MAX_POSTING_TEXT_BYTES), retained_fields=frozenset()
    )

    assert len(accepted.redacted_text) == MAX_POSTING_TEXT_BYTES
    with pytest.raises(QuarantinedPosting) as caught:
        sanitize_posting(
            posting(raw_text="x" * (MAX_POSTING_TEXT_BYTES + 1)),
            retained_fields=frozenset(),
        )
    assert caught.value.code == "text_too_large"


def test_url_userinfo_is_rejected_without_exposing_credentials() -> None:
    value = "https://user:actual-secret@example.com/job"

    with pytest.raises(QuarantinedPosting) as caught:
        sanitize_posting(posting(canonical_url=value), retained_fields=frozenset())

    assert caught.value.code == "unsafe_url"
    assert "actual-secret" not in str(caught.value)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "/relative/job",
        "//jobs.example/job",
        "jobs.example/job",
        "javascript:alert(1)",
        "ftp://jobs.example/job",
    ],
)
def test_only_absolute_http_source_urls_are_accepted(url: str) -> None:
    with pytest.raises(QuarantinedPosting) as caught:
        sanitize_posting(posting(canonical_url=url), retained_fields=frozenset())
    assert caught.value.code == "unsafe_url"


def test_direct_url_must_also_be_an_absolute_http_url() -> None:
    with pytest.raises(QuarantinedPosting) as caught:
        sanitize_posting(
            posting(direct_url="//jobs.example/apply"), retained_fields=frozenset()
        )
    assert caught.value.code == "unsafe_url"


def test_oversized_canonical_payload_becomes_typed_quarantine() -> None:
    with pytest.raises(QuarantinedPosting) as caught:
        sanitize_posting(
            posting(raw_payload={"description": "x" * (2 * 1024 * 1024)}),
            retained_fields=frozenset({"description"}),
        )

    assert caught.value.code == "json_too_large"
    assert "description" not in str(caught.value)


def test_invalid_canonical_payload_becomes_typed_quarantine() -> None:
    with pytest.raises(QuarantinedPosting) as caught:
        sanitize_posting(
            posting(raw_payload={"score": float("nan")}),
            retained_fields=frozenset({"score"}),
        )

    assert caught.value.code == "unsafe_payload"


@pytest.mark.parametrize(
    "overrides",
    [
        {"raw_text": "\ud800"},
        {"raw_payload": {"label": "\ud800"}},
    ],
)
def test_invalid_unicode_content_becomes_typed_quarantine(overrides: dict[str, object]) -> None:
    with pytest.raises(QuarantinedPosting) as caught:
        sanitize_posting(posting(**overrides), retained_fields=frozenset({"label"}))

    assert caught.value.code == "unsafe_payload"


@pytest.mark.parametrize(
    "overrides",
    [
        {"external_id": "recruiter@example.com"},
        {"external_id": "864-555-1234"},
        {"external_id": "access_token=actual-secret"},
        {"canonical_url": "https://jobs.example/jobs/recruiter@example.com"},
        {"canonical_url": "https://jobs.example/jobs/864-555-1234"},
        {"canonical_url": "https://jobs.example/token/actual-secret"},
        {"canonical_url": "https://jobs.example/\ud800"},
        {"direct_url": "https://jobs.example/apply/password/actual-secret"},
    ],
)
def test_identity_fields_with_pii_or_secrets_are_quarantined_without_raw_values(
    overrides: dict[str, str],
) -> None:
    raw_value = next(iter(overrides.values()))

    with pytest.raises(QuarantinedPosting) as caught:
        sanitize_posting(posting(**overrides), retained_fields=frozenset())

    assert caught.value.code == "unsafe_identity"
    assert raw_value not in str(caught.value)
    assert not hasattr(caught.value, "external_id")


@pytest.mark.parametrize(
    "overrides",
    [
        {"external_id": "x" * 513},
        {"canonical_url": f"https://jobs.example/{'x' * 2049}"},
        {"canonical_url": f"https://jobs.example/{'%41' * 1000}"},
        {"direct_url": f"https://jobs.example/{'x' * 2049}"},
    ],
)
def test_identity_fields_are_bounded_before_persistence(overrides: dict[str, str]) -> None:
    with pytest.raises(QuarantinedPosting) as caught:
        sanitize_posting(posting(**overrides), retained_fields=frozenset())

    assert caught.value.code == "identity_too_large"


def test_deeply_encoded_identity_secret_is_quarantined() -> None:
    path = "token/actual-secret"
    for _ in range(3):
        path = quote(path, safe="")

    with pytest.raises(QuarantinedPosting) as caught:
        sanitize_posting(
            posting(canonical_url=f"https://jobs.example/{path}"),
            retained_fields=frozenset(),
        )

    assert caught.value.code == "unsafe_identity"


def test_url_query_values_are_redacted_without_dropping_safe_values() -> None:
    result = sanitize_posting(
        posting(
            canonical_url=(
                "https://jobs.example/1?lang=en&email=recruiter%40example.com"
                "&phone=864-555-1234"
            ),
            direct_url=(
                "https://jobs.example/apply?ref=board&contact=talent%40example.com"
            ),
        ),
        retained_fields=frozenset(),
    )

    canonical_query = parse_qs(urlsplit(result.canonical_url).query)
    direct_query = parse_qs(urlsplit(result.direct_url or "").query)
    assert canonical_query == {
        "email": ["[EMAIL]"],
        "lang": ["en"],
        "phone": ["[PHONE]"],
    }
    assert direct_query == {"contact": ["[EMAIL]"], "ref": ["board"]}
    assert "recruiter@example.com" not in result.model_dump_json()
    assert "864-555-1234" not in result.model_dump_json()


def test_hashes_are_deterministic_and_distinguish_original_from_stored_content() -> None:
    item = posting(raw_text="Email recruiter@example.com", raw_payload={"team": "QA"})

    first = sanitize_posting(item, retained_fields=frozenset({"team"}))
    second = sanitize_posting(item, retained_fields=frozenset({"team"}))

    assert first.original_content_hash == second.original_content_hash
    assert first.stored_content_hash == second.stored_content_hash
    assert first.original_content_hash != first.stored_content_hash


def test_snapshot_hashes_cover_consumed_title_and_company_metadata() -> None:
    first = sanitize_posting(
        posting(title="QA Engineer", company="Example One"), retained_fields=frozenset()
    )
    corrected = sanitize_posting(
        posting(title="Senior QA Engineer", company="Example Two"), retained_fields=frozenset()
    )

    assert corrected.original_content_hash != first.original_content_hash
    assert corrected.stored_content_hash != first.stored_content_hash


def test_sanitized_payload_is_deeply_immutable_and_remains_json_serializable() -> None:
    result = sanitize_posting(
        posting(
            raw_payload={
                "department": {
                    "name": "QA",
                    "locations": ["Remote", {"region": "US"}],
                }
            }
        ),
        retained_fields=frozenset({"department"}),
    )

    with pytest.raises(TypeError):
        result.sanitized_payload["new"] = "unsafe"
    with pytest.raises(TypeError):
        result.sanitized_payload["department"]["name"] = "changed"
    with pytest.raises(TypeError):
        result.sanitized_payload["department"]["locations"].append("On-site")
    with pytest.raises(TypeError):
        result.sanitized_payload["department"]["locations"][1]["region"] = "EU"

    expected = {
        "department": {
            "locations": ["Remote", {"region": "US"}],
            "name": "QA",
        }
    }
    assert result.model_dump(mode="json")["sanitized_payload"] == expected
    assert json.loads(result.model_dump_json())["sanitized_payload"] == expected
