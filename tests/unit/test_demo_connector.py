"""Offline contract tests for the built-in deterministic source connector."""

import socket
from datetime import UTC, datetime

import pytest

from app.documents.resume_variant_selector import load_variants
from app.domain.job import RawSource
from app.scoring.scoring_rules import load_rules
from app.services.analyze_posting import analyze_posting
from app.sources.contracts import ScanRequest, SourceConfig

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
