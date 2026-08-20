"""Explicit registration and safe orchestration for source connectors."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from app.security.persisted_value_policy import JsonValue, validate_persisted_json
from app.security.posting_sanitizer import (
    QuarantineCode,
    QuarantinedPosting,
    SanitizedPosting,
)
from app.security.source_policy import SourcePolicy
from app.sources.contracts import ScanRequest, SourceCheckpoint, SourceConnector, freeze_json_object


class DuplicateConnectorError(ValueError):
    """Raised when two connectors claim the same stable source ID."""


class UnknownConnectorError(LookupError):
    """Raised when no connector has been registered for an ID."""


class UnsafeConnectorError(TypeError):
    """Raised when a registered connector has no sanitizing orchestration path."""


@dataclass(frozen=True)
class QuarantinedPostingValue:
    """Immutable, content-free representation of a rejected connector item."""

    code: QuarantineCode
    external_id_hash: str

    @classmethod
    def from_exception(cls, error: QuarantinedPosting) -> QuarantinedPostingValue:
        return cls(code=error.code, external_id_hash=error.external_id_hash)


@dataclass(frozen=True)
class SafeScanPage:
    """Immutable, sanitized scan output available to persistence services."""

    items: tuple[SanitizedPosting | QuarantinedPostingValue, ...]
    response_metadata: dict[str, JsonValue]

    def __post_init__(self) -> None:
        validated = validate_persisted_json(self.response_metadata, context="metadata")
        if not isinstance(validated, dict):
            raise TypeError("response metadata must be a JSON object")
        frozen_items: list[SanitizedPosting | QuarantinedPostingValue] = []
        for item in self.items:
            if isinstance(item, QuarantinedPosting):
                frozen_items.append(QuarantinedPostingValue.from_exception(item))
            elif isinstance(item, QuarantinedPostingValue | SanitizedPosting):
                frozen_items.append(item)
            else:
                raise TypeError("safe scan items must be sanitized postings or quarantines")
        object.__setattr__(self, "items", tuple(frozen_items))
        object.__setattr__(self, "response_metadata", freeze_json_object(validated))


@runtime_checkable
class SafeSourceConnector(Protocol):
    source_id: str

    def scan_safely(
        self,
        request: ScanRequest,
        checkpoint: SourceCheckpoint | None,
        policy: SourcePolicy,
    ) -> SafeScanPage: ...


class RegisteredConnector:
    """Public safe facade; intentionally has no raw ``scan`` method."""

    def __init__(self, registry: ConnectorRegistry, source_id: str) -> None:
        self._registry = registry
        self.source_id = source_id

    def scan_safely(
        self,
        request: ScanRequest,
        checkpoint: SourceCheckpoint | None,
        policy: SourcePolicy,
    ) -> SafeScanPage:
        return self._registry.scan_safely(self.source_id, request, checkpoint, policy)


class ConnectorRegistry:
    def __init__(self) -> None:
        self._connectors: dict[str, SourceConnector] = {}

    def register(self, connector: SourceConnector) -> None:
        if connector.source_id in self._connectors:
            raise DuplicateConnectorError(connector.source_id)
        self._connectors[connector.source_id] = connector

    def _get_raw(self, source_id: str) -> SourceConnector:
        try:
            return self._connectors[source_id]
        except KeyError as exc:
            raise UnknownConnectorError(source_id) from exc

    def get(self, source_id: str) -> RegisteredConnector:
        """Return a safe facade rather than the raw low-level connector protocol."""
        self._get_raw(source_id)
        return RegisteredConnector(self, source_id)

    def scan_safely(
        self,
        source_id: str,
        request: ScanRequest,
        checkpoint: SourceCheckpoint | None,
        policy: SourcePolicy,
    ) -> SafeScanPage:
        """Run the registry-facing path that must sanitize before caller use."""
        connector = self._get_raw(source_id)
        if connector.source_id != source_id or not isinstance(connector, SafeSourceConnector):
            raise UnsafeConnectorError(source_id)
        return connector.scan_safely(request, checkpoint, policy)
