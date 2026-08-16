"""Human-reviewed access policy required before a source may be scanned."""

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict

from app.security.secret_fields import is_secret_field


class AccessMethod(str, Enum):
    DEMO = "demo"
    OFFICIAL_API = "official_api"
    APPROVED_FEED = "approved_feed"
    LICENSED_AGGREGATOR = "licensed_aggregator"
    PERMITTED_PUBLIC_PAGE = "permitted_public_page"


class SourcePolicy(BaseModel):
    model_config = ConfigDict(frozen=True)

    access_method: AccessMethod
    policy_terms_url: str | None = None
    reviewed_at: datetime
    review_expires_at: datetime | None = None
    retained_fields: frozenset[str] = frozenset()


class SourcePolicyError(ValueError):
    """Raised when source access has not passed a current policy review."""


def validate_source_policy(policy: SourcePolicy, *, now: datetime) -> None:
    """Reject unreviewed, stale, or unsafe source policies."""
    if policy.access_method is not AccessMethod.DEMO and not policy.policy_terms_url:
        raise SourcePolicyError("production sources require a policy/terms URL")
    try:
        if policy.reviewed_at > now:
            raise SourcePolicyError("source policy review cannot be in the future")
        if policy.access_method is not AccessMethod.DEMO and policy.review_expires_at is None:
            raise SourcePolicyError("production source policy reviews require an expiry")
        if policy.review_expires_at is not None:
            if policy.review_expires_at <= policy.reviewed_at:
                raise SourcePolicyError("source policy expiry must follow its review")
            if policy.review_expires_at <= now:
                raise SourcePolicyError("source policy review has expired")
    except TypeError:
        raise SourcePolicyError("source policy timestamps must use a consistent timezone") from None
    if any(is_secret_field(name) for name in policy.retained_fields):
        raise SourcePolicyError("secret-like fields cannot be retained")
