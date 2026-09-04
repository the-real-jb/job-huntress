"""Immutable data contracts shared by source connector implementations."""

from datetime import datetime
from typing import Any, NoReturn, Protocol, cast, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from app.security.persisted_value_policy import validate_persisted_json


class _FrozenDict(dict[str, Any]):
    """A JSON object that preserves dict compatibility without mutable ingress."""

    @staticmethod
    def _immutable() -> NoReturn:
        raise TypeError("source DTO JSON is immutable")

    def __setitem__(self, key: str, value: Any) -> NoReturn:
        self._immutable()

    def __delitem__(self, key: str) -> NoReturn:
        self._immutable()

    def clear(self) -> NoReturn:
        self._immutable()

    def pop(self, key: str, default: Any = None) -> NoReturn:
        self._immutable()

    def popitem(self) -> NoReturn:
        self._immutable()

    def setdefault(self, key: str, default: Any = None) -> NoReturn:
        self._immutable()

    def update(self, *args: Any, **kwargs: Any) -> NoReturn:
        self._immutable()

    def __ior__(self, other: object) -> NoReturn:  # type: ignore[misc]
        self._immutable()


class _FrozenList(list[Any]):
    """A JSON array that rejects every ordinary in-place mutation operation."""

    @staticmethod
    def _immutable() -> NoReturn:
        raise TypeError("source DTO JSON is immutable")

    def __setitem__(  # type: ignore[override]
        self, key: int | slice, value: Any
    ) -> NoReturn:
        self._immutable()

    def __delitem__(self, key: int | slice) -> NoReturn:  # type: ignore[override]
        self._immutable()

    def append(self, value: Any) -> NoReturn:
        self._immutable()

    def clear(self) -> NoReturn:
        self._immutable()

    def extend(self, values: Any) -> NoReturn:
        self._immutable()

    def insert(self, index: int, value: Any) -> NoReturn:  # type: ignore[override]
        self._immutable()

    def pop(self, index: int = -1) -> NoReturn:  # type: ignore[override]
        self._immutable()

    def remove(self, value: Any) -> NoReturn:
        self._immutable()

    def reverse(self) -> NoReturn:
        self._immutable()

    def sort(self, *args: Any, **kwargs: Any) -> NoReturn:
        self._immutable()

    def __iadd__(self, values: Any) -> NoReturn:  # type: ignore[misc]
        self._immutable()

    def __imul__(self, value: int) -> NoReturn:  # type: ignore[misc, override]
        self._immutable()


def _freeze_json(value: JsonValue) -> JsonValue:
    if isinstance(value, dict):
        return cast(
            JsonValue,
            _FrozenDict({key: _freeze_json(item) for key, item in value.items()}),
        )
    if isinstance(value, list):
        return cast(JsonValue, _FrozenList(_freeze_json(item) for item in value))
    return value


def freeze_json_object(value: JsonValue) -> dict[str, JsonValue]:
    """Return a recursively immutable JSON object that still serializes as JSON."""
    if not isinstance(value, dict):
        raise TypeError("source DTO JSON must be an object")
    return cast(dict[str, JsonValue], _freeze_json(value))


class SourceCapabilities(BaseModel):
    model_config = ConfigDict(frozen=True)

    supports_pagination: bool = False
    supports_incremental: bool = False


class SourceConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    options: dict[str, JsonValue] = Field(default_factory=dict)
    env_refs: dict[str, str] = Field(default_factory=dict)

    @field_validator("options")
    @classmethod
    def freeze_options(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        validated = validate_persisted_json(value, context="config options")
        return freeze_json_object(validated)

    @field_validator("env_refs")
    @classmethod
    def freeze_environment_references(cls, value: dict[str, str]) -> dict[str, str]:
        return cast(dict[str, str], _FrozenDict(value))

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

    @field_validator("raw_payload")
    @classmethod
    def freeze_raw_payload(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        return freeze_json_object(cast(JsonValue, value))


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
        return freeze_json_object(validated)


@runtime_checkable
class SourceConnector(Protocol):
    source_id: str
    version: str
    config_schema_version: str
    capabilities: SourceCapabilities

    def validate(self, config: SourceConfig) -> None: ...

    def scan(self, request: ScanRequest, checkpoint: SourceCheckpoint | None) -> ScanPage: ...
