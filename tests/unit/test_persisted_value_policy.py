import pytest

from app.security.persisted_value_policy import (
    MAX_CANONICAL_JSON_BYTES,
    UnsafePersistedValue,
    validate_persisted_json,
)


@pytest.mark.parametrize(
    "value",
    [
        {"filter": {"Authorization": "Bearer actual-secret"}},
        {"items": [{"accessToken": "actual-secret"}]},
        {"nested": {"private_key": "actual-secret"}},
    ],
)
def test_nested_secret_like_keys_are_rejected(value: dict[str, object]) -> None:
    with pytest.raises(UnsafePersistedValue) as caught:
        validate_persisted_json(value, context="query")

    assert "actual-secret" not in str(caught.value)


@pytest.mark.parametrize(
    "url",
    [
        "https://user:password@example.com/job",
        "https://example.com/job?token=actual-secret",
        "https://example.com/job?Access_Token=actual-secret",
        "//user:password@example.com/job",
        "//example.com/job?token=actual-secret",
    ],
)
def test_urls_with_userinfo_or_secret_query_keys_are_rejected(url: str) -> None:
    with pytest.raises(UnsafePersistedValue) as caught:
        validate_persisted_json({"nested": {"endpoint": url}}, context="config")

    assert url not in str(caught.value)


def test_canonical_json_limit_accepts_exact_boundary_and_rejects_one_more_byte() -> None:
    object_overhead = len(b'{"body":""}')
    exact = {"body": "x" * (MAX_CANONICAL_JSON_BYTES - object_overhead)}

    assert validate_persisted_json(exact, context="metadata") == exact

    oversized = {"body": exact["body"] + "x"}
    with pytest.raises(UnsafePersistedValue, match="metadata exceeds canonical JSON limit"):
        validate_persisted_json(oversized, context="metadata")


def test_validation_returns_a_canonical_copy_without_mutating_input() -> None:
    original = {"z": [1, {"safe": True}], "a": "value"}

    validated = validate_persisted_json(original, context="query")

    assert validated == {"a": "value", "z": [1, {"safe": True}]}
    assert validated is not original
    assert isinstance(validated, dict)
    assert validated["z"] is not original["z"]


def test_config_accepts_explicit_environment_variable_references() -> None:
    value = {
        "env_refs": {
            "api_key": "ADZUNA_API_KEY",
            "authorization": "JOB_BOARD_AUTHORIZATION",
        },
        "page_size": 100,
    }

    assert validate_persisted_json(value, context="config") == value


@pytest.mark.parametrize("environment_name", ["actual-secret", "9TOKEN", "has space", ""])
def test_environment_reference_values_must_be_names(environment_name: str) -> None:
    with pytest.raises(UnsafePersistedValue) as caught:
        validate_persisted_json(
            {"env_refs": {"api_key": environment_name}},
            context="config",
        )

    assert "invalid environment references" in str(caught.value)
    if environment_name:
        assert environment_name not in str(caught.value)


def test_environment_reference_exception_applies_only_at_config_root() -> None:
    with pytest.raises(UnsafePersistedValue):
        validate_persisted_json(
            {"nested": {"env_refs": {"api_key": "ADZUNA_API_KEY"}}},
            context="config",
        )

    with pytest.raises(UnsafePersistedValue):
        validate_persisted_json(
            {"env_refs": {"api_key": "ADZUNA_API_KEY"}},
            context="metadata",
        )
