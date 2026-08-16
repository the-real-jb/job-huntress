from datetime import UTC, datetime, timedelta

import pytest

from app.security.source_policy import (
    AccessMethod,
    SourcePolicy,
    SourcePolicyError,
    validate_source_policy,
)

UTC_NOW = datetime(2026, 8, 16, 12, tzinfo=UTC)


def production_policy(**overrides: object) -> SourcePolicy:
    values: dict[str, object] = {
        "access_method": AccessMethod.PERMITTED_PUBLIC_PAGE,
        "policy_terms_url": "https://example.com/terms",
        "reviewed_at": UTC_NOW - timedelta(days=30),
        "review_expires_at": UTC_NOW + timedelta(days=30),
    }
    values.update(overrides)
    return SourcePolicy.model_validate(values)


def test_valid_production_and_demo_policies_are_accepted() -> None:
    validate_source_policy(production_policy(), now=UTC_NOW)
    validate_source_policy(
        SourcePolicy(access_method=AccessMethod.DEMO, reviewed_at=UTC_NOW),
        now=UTC_NOW,
    )


@pytest.mark.parametrize(
    ("policy", "message"),
    [
        (production_policy(policy_terms_url=None), "policy/terms URL"),
        (production_policy(review_expires_at=None), "require an expiry"),
        (production_policy(reviewed_at=UTC_NOW + timedelta(seconds=1)), "future"),
        (
            production_policy(
                reviewed_at=UTC_NOW - timedelta(days=1),
                review_expires_at=UTC_NOW - timedelta(days=1),
            ),
            "must follow",
        ),
        (production_policy(review_expires_at=UTC_NOW), "expired"),
    ],
)
def test_policy_rejects_unsupported_or_stale_production_access(
    policy: SourcePolicy, message: str
) -> None:
    with pytest.raises(SourcePolicyError, match=message):
        validate_source_policy(policy, now=UTC_NOW)


@pytest.mark.parametrize("field", ["api_key", "accessToken", "Authorization", "cookie"])
def test_policy_rejects_secret_like_retained_fields(field: str) -> None:
    with pytest.raises(SourcePolicyError, match="cannot be retained"):
        validate_source_policy(production_policy(retained_fields={field}), now=UTC_NOW)
