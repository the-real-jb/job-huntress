"""Offline contract tests for the built-in deterministic source connector."""

import socket
from datetime import UTC, datetime

import pytest

from app.documents.resume_variant_selector import load_variants
from app.domain.job import RawSource
from app.scoring.scoring_rules import load_rules
from app.security.posting_sanitizer import QuarantinedPosting
from app.security.source_policy import AccessMethod, SourcePolicy, SourcePolicyError
from app.services.analyze_posting import analyze_posting
from app.sources.contracts import DiscoveredPosting, ScanRequest, SourceCheckpoint, SourceConfig

FIXED_NOW = datetime(2026, 8, 16, tzinfo=UTC)


def fail_on_network(*args: object, **kwargs: object) -> None:
    raise AssertionError("demo connector must not use the network")


def test_demo_connector_is_versioned_and_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.sources.demo import DemoConnector

    monkeypatch.setattr(socket, "create_connection", fail_on_network)
    connector = DemoConnector(clock=lambda: FIXED_NOW)
    page = connector.scan(ScanRequest(subscription_id="demo-default", config=SourceConfig()), None)

    assert (connector.source_id, connector.version, connector.config_schema_version) == (
        "demo",
        "1.0.0",
        "1",
    )
    assert [item.external_id for item in page.items] == ["demo-a", "demo-b", "demo-d"]
    assert page.exhausted is True


def test_registry_rejects_duplicate_ids() -> None:
    from app.sources.demo import DemoConnector
    from app.sources.registry import ConnectorRegistry, DuplicateConnectorError

    registry = ConnectorRegistry()
    registry.register(DemoConnector())

    with pytest.raises(DuplicateConnectorError):
        registry.register(DemoConnector())


def test_demo_items_have_stable_golden_grades() -> None:
    from app.sources.demo import DemoConnector

    page = DemoConnector(clock=lambda: FIXED_NOW).scan(
        ScanRequest(subscription_id="demo-default", config=SourceConfig()), None
    )
    grades = [
        analyze_posting(
            RawSource(
                source="demo",
                source_url=item.canonical_url,
                raw_text=item.raw_text,
                fetched_at=item.fetched_at,
            ),
            load_rules(),
            load_variants(),
        ).fit.grade.value
        for item in page.items
    ]

    assert grades == ["A", "B", "D"]


def test_safe_scan_validates_policy_and_sanitizes_each_item() -> None:
    from app.sources.demo import DemoConnector

    connector = DemoConnector(clock=lambda: FIXED_NOW)
    safe_items = connector.scan_safely(
        ScanRequest(subscription_id="demo-default", config=SourceConfig()),
        None,
        SourcePolicy(access_method=AccessMethod.DEMO, reviewed_at=FIXED_NOW),
    )

    assert [item.external_id for item in safe_items] == ["demo-a", "demo-b", "demo-d"]
    assert all(item.normalized_text for item in safe_items)

    with pytest.raises(SourcePolicyError):
        connector.scan_safely(
            ScanRequest(subscription_id="demo-default", config=SourceConfig()),
            None,
            SourcePolicy(access_method=AccessMethod.DEMO, reviewed_at=FIXED_NOW.replace(year=2027)),
        )


def test_safe_scan_quarantines_unsafe_raw_connector_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.sources import demo

    def unsafe_item(*args: object, **kwargs: object) -> DiscoveredPosting:
        return DiscoveredPosting(
            external_id="unsafe",
            canonical_url="https://demo.invalid/jobs/unsafe",
            raw_text="api_key=not-safe",
            fetched_at=FIXED_NOW,
        )

    monkeypatch.setattr(demo, "_load_demo_item", unsafe_item)
    connector = demo.DemoConnector(clock=lambda: FIXED_NOW)

    with pytest.raises(QuarantinedPosting):
        connector.scan_safely(
            ScanRequest(subscription_id="demo-default", config=SourceConfig()),
            None,
            SourcePolicy(access_method=AccessMethod.DEMO, reviewed_at=FIXED_NOW),
        )


def test_registry_rejects_unknown_id_and_demo_rejects_checkpoints() -> None:
    from app.sources.demo import DemoConnector, InvalidSourceCheckpoint
    from app.sources.registry import ConnectorRegistry, UnknownConnectorError

    with pytest.raises(UnknownConnectorError):
        ConnectorRegistry().get("missing")
    with pytest.raises(InvalidSourceCheckpoint):
        DemoConnector(clock=lambda: FIXED_NOW).scan(
            ScanRequest(subscription_id="demo-default", config=SourceConfig()),
            SourceCheckpoint(cursor="demo-b"),
        )


def test_registry_safe_scan_quarantines_before_callers_can_analyze(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.sources import demo
    from app.sources.registry import ConnectorRegistry

    def unsafe_item(*args: object, **kwargs: object) -> DiscoveredPosting:
        return DiscoveredPosting(
            external_id="unsafe",
            canonical_url="https://demo.invalid/jobs/unsafe",
            raw_text="password=not-safe",
            fetched_at=FIXED_NOW,
        )

    monkeypatch.setattr(demo, "_load_demo_item", unsafe_item)
    registry = ConnectorRegistry()
    registry.register(demo.DemoConnector(clock=lambda: FIXED_NOW))

    with pytest.raises(QuarantinedPosting):
        registry.scan_safely(
            "demo",
            ScanRequest(subscription_id="demo-default", config=SourceConfig()),
            None,
            SourcePolicy(access_method=AccessMethod.DEMO, reviewed_at=FIXED_NOW),
        )


def test_demo_safe_scan_rejects_non_demo_policies() -> None:
    from app.sources.demo import DemoConnector

    with pytest.raises(SourcePolicyError):
        DemoConnector(clock=lambda: FIXED_NOW).scan_safely(
            ScanRequest(subscription_id="demo-default", config=SourceConfig()),
            None,
            SourcePolicy(
                access_method=AccessMethod.OFFICIAL_API,
                policy_terms_url="https://example.test/terms",
                reviewed_at=FIXED_NOW,
                review_expires_at=FIXED_NOW.replace(year=2027),
            ),
        )


def test_registry_get_exposes_no_raw_scan_bypass() -> None:
    from app.sources.demo import DemoConnector
    from app.sources.registry import ConnectorRegistry

    registry = ConnectorRegistry()
    registry.register(DemoConnector(clock=lambda: FIXED_NOW))

    assert not hasattr(registry.get("demo"), "scan")
