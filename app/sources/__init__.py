"""Versioned connector contracts for job-posting sources."""

from app.sources.contracts import (
    DiscoveredPosting,
    ScanPage,
    ScanRequest,
    SourceCapabilities,
    SourceCheckpoint,
    SourceConfig,
    SourceConnector,
)

__all__ = [
    "DiscoveredPosting",
    "ScanPage",
    "ScanRequest",
    "SourceCapabilities",
    "SourceCheckpoint",
    "SourceConfig",
    "SourceConnector",
]
