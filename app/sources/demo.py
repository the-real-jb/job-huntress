"""Offline, deterministic source connector backed by packaged golden fixtures."""

from collections.abc import Callable
from datetime import UTC, datetime
from importlib.resources import files

from app.sources.contracts import (
    DiscoveredPosting,
    ScanPage,
    ScanRequest,
    SourceCapabilities,
    SourceCheckpoint,
    SourceConfig,
)

DEMO_SOURCE_ID = "demo"
_ITEMS = (
    ("demo-a", "AI QA Engineer", "Right Skale"),
    ("demo-b", "Senior SDET", "Quality First"),
    ("demo-d", "Software Engineer", "Bay Area Tech"),
)


class InvalidSourceConfig(ValueError):
    """Raised when the offline demo receives options it does not support."""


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
        fetched_at = self._clock()
        items = tuple(_load_demo_item(*item, fetched_at=fetched_at) for item in _ITEMS)
        return ScanPage(items=items, exhausted=True)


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
