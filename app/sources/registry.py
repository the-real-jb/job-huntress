"""Explicit registration and safe orchestration for source connectors."""

from typing import Protocol, runtime_checkable

from app.security.posting_sanitizer import SanitizedPosting
from app.security.source_policy import SourcePolicy
from app.sources.contracts import ScanRequest, SourceCheckpoint, SourceConnector


class DuplicateConnectorError(ValueError):
    """Raised when two connectors claim the same stable source ID."""


class UnknownConnectorError(LookupError):
    """Raised when no connector has been registered for an ID."""


class UnsafeConnectorError(TypeError):
    """Raised when a registered connector has no sanitizing orchestration path."""


@runtime_checkable
class SafeSourceConnector(Protocol):
    source_id: str

    def scan_safely(
        self,
        request: ScanRequest,
        checkpoint: SourceCheckpoint | None,
        policy: SourcePolicy,
    ) -> tuple[SanitizedPosting, ...]: ...


class ConnectorRegistry:
    def __init__(self) -> None:
        self._connectors: dict[str, SourceConnector] = {}

    def register(self, connector: SourceConnector) -> None:
        if connector.source_id in self._connectors:
            raise DuplicateConnectorError(connector.source_id)
        self._connectors[connector.source_id] = connector

    def get(self, source_id: str) -> SourceConnector:
        try:
            return self._connectors[source_id]
        except KeyError as exc:
            raise UnknownConnectorError(source_id) from exc

    def scan_safely(
        self,
        source_id: str,
        request: ScanRequest,
        checkpoint: SourceCheckpoint | None,
        policy: SourcePolicy,
    ) -> tuple[SanitizedPosting, ...]:
        """Run the registry-facing path that must sanitize before caller use."""
        connector = self.get(source_id)
        if connector.source_id != source_id or not isinstance(connector, SafeSourceConnector):
            raise UnsafeConnectorError(source_id)
        return connector.scan_safely(request, checkpoint, policy)
