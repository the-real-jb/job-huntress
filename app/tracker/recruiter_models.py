import uuid
from datetime import datetime, timezone
from typing import Any, cast

from pydantic import field_validator
from sqlalchemy import JSON, Column, UniqueConstraint, event
from sqlalchemy.orm import Session as SQLAlchemySession
from sqlmodel import Field, SQLModel

from app.security.persisted_value_policy import (
    JsonValue,
    UnsafePersistedValue,
    validate_persisted_json,
)
from app.tracker.mutable_json import NestedMutableDict


def new_uuid() -> str:
    return str(uuid.uuid4())


def utc_now() -> datetime:
    return datetime.now(timezone.utc)  # noqa: UP017 -- required helper contract


def _validated_mapping(value: object, *, context: str) -> dict[str, Any]:
    validated = validate_persisted_json(cast(JsonValue, value), context=context)
    if not isinstance(validated, dict):
        raise UnsafePersistedValue(f"{context} must be a JSON object")
    return cast(dict[str, Any], validated)


class SourceDefinition(SQLModel, table=True):
    __tablename__ = "source_definition"
    model_config = SQLModel.model_config.copy()
    model_config["validate_assignment"] = True

    id: str = Field(primary_key=True)
    adapter_kind: str
    adapter_version: str
    config_schema_version: str
    display_name: str
    credibility_tier: str
    access_method: str
    source_url: str | None = None
    policy_terms_url: str | None = None
    enabled: bool = False
    config_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(NestedMutableDict.as_mutable(JSON)),
    )
    retained_fields: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    policy_reviewed_at: datetime | None = None
    policy_review_expires_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)

    def __init__(self, **data: Any) -> None:
        if "config_json" in data:
            data["config_json"] = _validated_mapping(data["config_json"], context="config")
        super().__init__(**data)

    @field_validator("config_json")
    @classmethod
    def validate_config_json(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _validated_mapping(value, context="config")


class SourceSubscription(SQLModel, table=True):
    __tablename__ = "source_subscription"
    model_config = SQLModel.model_config.copy()
    model_config["validate_assignment"] = True

    id: str = Field(primary_key=True)
    source_definition_id: str = Field(foreign_key="source_definition.id", index=True)
    name: str
    query_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(NestedMutableDict.as_mutable(JSON)),
    )
    enabled: bool = False
    created_at: datetime = Field(default_factory=utc_now)

    def __init__(self, **data: Any) -> None:
        if "query_json" in data:
            data["query_json"] = _validated_mapping(data["query_json"], context="query")
        super().__init__(**data)

    @field_validator("query_json")
    @classmethod
    def validate_query_json(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _validated_mapping(value, context="query")


class ScanInvocation(SQLModel, table=True):
    __tablename__ = "scan_invocation"

    id: str = Field(default_factory=new_uuid, primary_key=True)
    trigger: str
    status: str = "running"
    started_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = None
    counts: dict[str, int] = Field(default_factory=dict, sa_column=Column(JSON))
    error_summary: str | None = None


class ScanRun(SQLModel, table=True):
    __tablename__ = "scan_run"
    model_config = SQLModel.model_config.copy()
    model_config["validate_assignment"] = True

    id: str = Field(default_factory=new_uuid, primary_key=True)
    invocation_id: str = Field(foreign_key="scan_invocation.id", index=True)
    subscription_id: str = Field(foreign_key="source_subscription.id", index=True)
    status: str = "running"
    adapter_version: str
    config_schema_version: str
    started_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = None
    counts: dict[str, int] = Field(default_factory=dict, sa_column=Column(JSON))
    response_metadata: dict[str, JsonValue] = Field(
        default_factory=dict,
        sa_column=Column(NestedMutableDict.as_mutable(JSON)),
    )
    error_summary: str | None = None

    def __init__(self, **data: Any) -> None:
        if "response_metadata" in data:
            data["response_metadata"] = _validated_mapping(
                data["response_metadata"],
                context="metadata",
            )
        super().__init__(**data)

    @field_validator("response_metadata")
    @classmethod
    def validate_response_metadata(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        validated = validate_persisted_json(value, context="metadata")
        return cast(dict[str, JsonValue], validated)


class SourcePosting(SQLModel, table=True):
    __tablename__ = "source_posting"
    __table_args__ = (UniqueConstraint("source_definition_id", "external_id"),)

    id: str = Field(default_factory=new_uuid, primary_key=True)
    source_definition_id: str = Field(foreign_key="source_definition.id", index=True)
    external_id: str
    canonical_url: str
    direct_url: str | None = None
    availability: str = "open"
    first_seen_at: datetime = Field(default_factory=utc_now)
    last_seen_at: datetime = Field(default_factory=utc_now)


class PostingSnapshot(SQLModel, table=True):
    __tablename__ = "posting_snapshot"
    __table_args__ = (UniqueConstraint("source_posting_id", "original_content_hash"),)

    id: str = Field(default_factory=new_uuid, primary_key=True)
    source_posting_id: str = Field(foreign_key="source_posting.id", index=True)
    redacted_text: str
    normalized_text: str
    title: str | None = None
    company: str | None = None
    sanitized_payload: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    original_content_hash: str
    stored_content_hash: str
    fetched_at: datetime
    created_at: datetime = Field(default_factory=utc_now)


class JobLeadSourceLink(SQLModel, table=True):
    __tablename__ = "job_lead_source_link"

    job_lead_id: str = Field(primary_key=True, foreign_key="joblead.id")
    source_posting_id: str = Field(foreign_key="source_posting.id", unique=True, index=True)
    current_snapshot_id: str = Field(foreign_key="posting_snapshot.id", index=True)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class ScanObservation(SQLModel, table=True):
    __tablename__ = "scan_observation"
    __table_args__ = (UniqueConstraint("scan_run_id", "source_posting_id"),)

    id: str = Field(default_factory=new_uuid, primary_key=True)
    scan_run_id: str = Field(foreign_key="scan_run.id", index=True)
    source_posting_id: str | None = Field(
        default=None,
        foreign_key="source_posting.id",
        index=True,
    )
    posting_snapshot_id: str | None = Field(default=None, foreign_key="posting_snapshot.id")
    external_id: str
    outcome: str
    observed_at: datetime = Field(default_factory=utc_now)
    safe_error_code: str | None = None
    error_summary: str | None = None


class AnalysisFinding(SQLModel, table=True):
    __tablename__ = "analysis_finding"

    id: str = Field(default_factory=new_uuid, primary_key=True)
    analysis_key: str = Field(unique=True, index=True)
    posting_snapshot_id: str | None = Field(
        default=None,
        foreign_key="posting_snapshot.id",
        index=True,
    )
    job_lead_id: str | None = Field(default=None, foreign_key="joblead.id", index=True)
    kind: str = "job.prescreen"
    producer_key: str
    producer_version: str
    output_schema_version: str
    config_hash: str | None = None
    deterministic: bool = True
    input_manifest: dict[str, Any] = Field(sa_column=Column(JSON))
    payload: dict[str, Any] = Field(sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utc_now)


class AnalysisFindingInput(SQLModel, table=True):
    __tablename__ = "analysis_finding_input"
    __table_args__ = (UniqueConstraint("analysis_finding_id", "position"),)

    id: str = Field(default_factory=new_uuid, primary_key=True)
    analysis_finding_id: str = Field(foreign_key="analysis_finding.id", index=True)
    position: int
    subject_type: str
    subject_id: str
    content_hash: str


class OutboxEvent(SQLModel, table=True):
    __tablename__ = "outbox_event"

    id: str = Field(default_factory=new_uuid, primary_key=True)
    schema_version: str = "1"
    event_type: str
    aggregate_type: str
    aggregate_id: str
    aggregate_hash: str
    allowlist_class: str = "job_public"
    payload: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    state: str = "pending"
    attempts: int = 0
    created_at: datetime = Field(default_factory=utc_now)
    delivered_at: datetime | None = None


def _validate_persisted_json_before_flush(
    session: SQLAlchemySession,
    _flush_context: object,
    _instances: object,
) -> None:
    for instance in session.new.union(session.dirty):
        if isinstance(instance, SourceDefinition):
            _validated_mapping(instance.config_json, context="config")
        elif isinstance(instance, SourceSubscription):
            _validated_mapping(instance.query_json, context="query")
        elif isinstance(instance, ScanRun):
            _validated_mapping(instance.response_metadata, context="metadata")


event.listen(SQLAlchemySession, "before_flush", _validate_persisted_json_before_flush)
