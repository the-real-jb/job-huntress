"""Offline, deterministic source connector backed by packaged golden fixtures."""

from collections.abc import Callable
from datetime import UTC, datetime
from importlib.resources import files

from app.security.posting_sanitizer import QuarantinedPosting, SanitizedPosting, sanitize_posting
from app.security.source_policy import (
    AccessMethod,
    SourcePolicy,
    SourcePolicyError,
    validate_source_policy,
)
from app.sources.contracts import (
    DiscoveredPosting,
    ScanPage,
    ScanRequest,
    SourceCapabilities,
    SourceCheckpoint,
    SourceConfig,
)
from app.sources.registry import QuarantinedPostingValue, SafeScanPage

DEMO_SOURCE_ID = "demo"
_ITEMS = (
    ("demo-a", "AI QA Engineer", "Right Skale"),
    ("demo-b", "Senior SDET", "Quality First"),
    ("demo-d", "Software Engineer", "Bay Area Tech"),
)


class InvalidSourceConfig(ValueError):
    """Raised when the offline demo receives options it does not support."""


class InvalidSourceCheckpoint(ValueError):
    """Raised because the one-page demo has no resumable cursor."""


def utc_now() -> datetime:
    return datetime.now(UTC)


class DemoConnector:
    source_id = DEMO_SOURCE_ID
    version = "1.0.0"
    config_schema_version = "1"
    capabilities = SourceCapabilities(supports_pagination=False, supports_incremental=False)

    def __init__(self, clock: Callable[[], datetime] = utc_now) -> None:
        self._clock = clock

    def validate(self, config: SourceConfig) -> None:
        if config.options:
            raise InvalidSourceConfig("demo connector accepts no options")

    def scan(self, request: ScanRequest, checkpoint: SourceCheckpoint | None) -> ScanPage:
        self.validate(request.config)
        if checkpoint is not None:
            raise InvalidSourceCheckpoint("demo connector does not support checkpoints")
        items = self._raw_items(self._clock())
        return ScanPage(items=items, exhausted=True)

    def scan_safely(
        self,
        request: ScanRequest,
        checkpoint: SourceCheckpoint | None,
        policy: SourcePolicy,
    ) -> SafeScanPage:
        """Validate source access and sanitize every raw item before downstream use."""
        now = self._clock()
        if policy.access_method is not AccessMethod.DEMO:
            raise SourcePolicyError("demo connector requires a demo source policy")
        validate_source_policy(policy, now=now)
        page = self.scan(request, checkpoint)
        safe_items: list[SanitizedPosting | QuarantinedPostingValue] = []
        for item in page.items:
            try:
                safe_items.append(sanitize_posting(item, retained_fields=policy.retained_fields))
            except QuarantinedPosting as exc:
                safe_items.append(QuarantinedPostingValue.from_exception(exc))
        return SafeScanPage(
            items=tuple(safe_items),
            response_metadata=page.response_metadata,
        )

    @staticmethod
    def _raw_items(fetched_at: datetime) -> tuple[DiscoveredPosting, ...]:
        return tuple(_load_demo_item(*item, fetched_at=fetched_at) for item in _ITEMS)


def _load_demo_item(
    external_id: str, title: str, company: str, *, fetched_at: datetime
) -> DiscoveredPosting:
    text = files("app.sources.assets").joinpath(f"{external_id}.txt").read_text(encoding="utf-8")
    return DiscoveredPosting(
        external_id=external_id,
        canonical_url=f"https://demo.invalid/jobs/{external_id}",
        title=title,
        company=company,
        raw_text=text,
        fetched_at=fetched_at,
    )
