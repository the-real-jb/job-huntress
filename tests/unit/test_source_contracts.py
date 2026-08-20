from dataclasses import FrozenInstanceError
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.security.persisted_value_policy import UnsafePersistedValue
from app.security.posting_sanitizer import QuarantinedPosting
from app.sources.contracts import (
    DiscoveredPosting,
    ScanPage,
    ScanRequest,
    SourceCapabilities,
    SourceCheckpoint,
    SourceConfig,
    SourceConnector,
)
from app.sources.registry import QuarantinedPostingValue, SafeScanPage


class StructuralConnector:
    source_id = "structural"
    version = "1.0.0"
    config_schema_version = "1"
    capabilities = SourceCapabilities()

    def validate(self, config: SourceConfig) -> None:
        return None

    def scan(self, request: ScanRequest, checkpoint: SourceCheckpoint | None) -> ScanPage:
        return ScanPage(items=(), exhausted=True)


def test_source_connector_exposes_versioned_provenance() -> None:
    connector: SourceConnector = StructuralConnector()

    assert isinstance(connector, SourceConnector)
    assert connector.source_id == "structural"
    assert connector.version == "1.0.0"
    assert connector.config_schema_version == "1"


def test_source_config_allows_environment_names_but_rejects_values() -> None:
    config = SourceConfig(env_refs={"api_key": "ADZUNA_API_KEY"})

    assert config.env_refs == {"api_key": "ADZUNA_API_KEY"}
    with pytest.raises(UnsafePersistedValue) as caught:
        SourceConfig(env_refs={"api_key": "actual-secret"})

    assert "actual-secret" not in str(caught.value)


def test_scan_page_rejects_unsafe_response_metadata() -> None:
    with pytest.raises(UnsafePersistedValue):
        ScanPage(
            items=(),
            exhausted=True,
            response_metadata={"nested": {"accessToken": "actual-secret"}},
        )


def test_connector_dtos_are_frozen_and_page_size_is_bounded() -> None:
    request = ScanRequest(subscription_id="sub-1", config=SourceConfig())

    with pytest.raises(ValidationError):
        request.page_size = 20
    with pytest.raises(ValidationError):
        ScanRequest(subscription_id="sub-1", config=SourceConfig(), page_size=101)


def test_discovered_posting_and_checkpoint_capture_scan_inputs() -> None:
    fetched_at = datetime(2026, 8, 16, tzinfo=UTC)
    posting = DiscoveredPosting(
        external_id="job-1",
        canonical_url="https://jobs.example/1",
        raw_text="QA Engineer",
        fetched_at=fetched_at,
    )
    checkpoint = SourceCheckpoint(cursor="next-page")

    assert posting.fetched_at == fetched_at
    assert checkpoint.cursor == "next-page"


def test_source_config_cannot_be_mutated_after_validation() -> None:
    original_options = {"nested": {"team": "QA"}, "locations": ["Remote"]}
    original_refs = {"api_key": "ADZUNA_API_KEY"}
    config = SourceConfig(options=original_options, env_refs=original_refs)

    original_options["nested"]["Authorization"] = "Bearer actual-secret"
    original_refs["api_key"] = "actual-secret"

    assert config.options == {"locations": ["Remote"], "nested": {"team": "QA"}}
    assert config.env_refs == {"api_key": "ADZUNA_API_KEY"}
    with pytest.raises(TypeError):
        config.options["token"] = "actual-secret"
    with pytest.raises(TypeError):
        config.options["nested"]["Authorization"] = "Bearer actual-secret"
    with pytest.raises(TypeError):
        config.options["locations"].append("On-site")
    with pytest.raises(TypeError):
        config.env_refs["api_key"] = "actual-secret"


def test_scan_response_metadata_cannot_be_mutated_after_validation() -> None:
    original = {"nested": {"page": 1}, "items": ["safe"]}
    page = ScanPage(items=(), exhausted=True, response_metadata=original)

    original["nested"]["accessToken"] = "actual-secret"

    assert page.response_metadata == {"items": ["safe"], "nested": {"page": 1}}
    with pytest.raises(TypeError):
        page.response_metadata["token"] = "actual-secret"
    with pytest.raises(TypeError):
        page.response_metadata["nested"]["Authorization"] = "actual-secret"
    with pytest.raises(TypeError):
        page.response_metadata["items"].append("unsafe")


def test_safe_scan_page_cannot_be_mutated_after_validation() -> None:
    original = {"nested": {"page": 1}, "items": ["safe"]}
    page = SafeScanPage(items=(), response_metadata=original)

    original["nested"]["accessToken"] = "actual-secret"

    assert page.response_metadata == {"items": ["safe"], "nested": {"page": 1}}
    with pytest.raises(TypeError):
        page.response_metadata["nested"]["Authorization"] = "actual-secret"


def test_safe_scan_page_converts_mutable_quarantine_to_frozen_value() -> None:
    error = QuarantinedPosting("posting contains secret material", external_id="actual-secret")
    page = SafeScanPage(items=(error,), response_metadata={})
    item = page.items[0]

    assert isinstance(item, QuarantinedPostingValue)
    original_hash = item.external_id_hash
    error.external_id_hash = "forged"
    assert item.external_id_hash == original_hash
    with pytest.raises(FrozenInstanceError):
        item.external_id_hash = "forged"
