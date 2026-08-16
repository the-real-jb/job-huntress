"""Explicit source connector registration with clear lookup failures."""

from app.sources.contracts import SourceConnector


class DuplicateConnectorError(ValueError):
    """Raised when two connectors claim the same stable source ID."""


class UnknownConnectorError(LookupError):
    """Raised when no connector has been registered for an ID."""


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
