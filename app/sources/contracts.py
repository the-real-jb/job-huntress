"""Immutable data contracts shared by source connector implementations."""

from datetime import datetime
from typing import Protocol, cast, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from app.security.persisted_value_policy import validate_persisted_json


class SourceCapabilities(BaseModel):
    model_config = ConfigDict(frozen=True)

    supports_pagination: bool = False
    supports_incremental: bool = False


class SourceConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    options: dict[str, JsonValue] = Field(default_factory=dict)
    env_refs: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_for_persistence(self) -> "SourceConfig":
        validate_persisted_json(self.model_dump(mode="json"), context="config")
        return self


class ScanRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    subscription_id: str
    config: SourceConfig
    page_size: int = Field(default=100, ge=1, le=100)


class SourceCheckpoint(BaseModel):
    model_config = ConfigDict(frozen=True)

    cursor: str


class DiscoveredPosting(BaseModel):
    model_config = ConfigDict(frozen=True)

    external_id: str
    canonical_url: str
    direct_url: str | None = None
    title: str | None = None
    company: str | None = None
    raw_text: str
    raw_payload: dict[str, JsonValue] = Field(default_factory=dict)
    fetched_at: datetime


class ScanPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    items: tuple[DiscoveredPosting, ...]
    next_cursor: str | None = None
    exhausted: bool
    response_metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("response_metadata")
    @classmethod
    def validate_metadata(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        validated = validate_persisted_json(value, context="metadata")
        return cast(dict[str, JsonValue], validated)


@runtime_checkable
class SourceConnector(Protocol):
    source_id: str
    version: str
    config_schema_version: str
    capabilities: SourceCapabilities

    def validate(self, config: SourceConfig) -> None: ...

    def scan(self, request: ScanRequest, checkpoint: SourceCheckpoint | None) -> ScanPage: ...
