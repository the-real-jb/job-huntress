"""Sanitize untrusted connector results before they reach persistent storage."""

import json
import re
from datetime import datetime
from hashlib import sha256
from typing import cast
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, JsonValue, field_validator

from app.security.persisted_value_policy import validate_persisted_json
from app.security.pii_redaction import redact
from app.security.secret_fields import is_secret_field
from app.sources.contracts import DiscoveredPosting, freeze_json_object

MAX_POSTING_TEXT_BYTES = 1024 * 1024

_AUTHORIZATION = re.compile(r"(?i)\bauthorization\s*:\s*(?:bearer|basic)\s+\S+")
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|password|secret)\s*[=:]\s*\S+"
)
_PRIVATE_KEY_MARKER = re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")


class QuarantinedPosting(ValueError):
    """Safe, value-free rejection raised for secret-bearing source content."""

    def __init__(self, reason: str, *, external_id: str) -> None:
        self.reason = reason
        self.external_id_hash = sha256(external_id.encode()).hexdigest()
        super().__init__(reason)


class UnsafeSourceUrl(ValueError):
    """Raised when a posting URL cannot safely be retained."""


class SanitizedPosting(BaseModel):
    model_config = ConfigDict(frozen=True)

    external_id: str
    canonical_url: str
    direct_url: str | None
    title: str | None
    company: str | None
    redacted_text: str
    normalized_text: str
    sanitized_payload: dict[str, JsonValue]
    original_content_hash: str
    stored_content_hash: str
    fetched_at: datetime

    @field_validator("sanitized_payload")
    @classmethod
    def freeze_sanitized_payload(
        cls, value: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        return freeze_json_object(cast(JsonValue, value))


def contains_secret_material(value: JsonValue) -> bool:
    """Return whether JSON-like untrusted content contains credential material."""
    if isinstance(value, dict):
        return any(
            is_secret_field(name) or contains_secret_material(child)
            for name, child in value.items()
        )
    if isinstance(value, list | tuple):
        return any(contains_secret_material(child) for child in value)
    if isinstance(value, str):
        return bool(
            _AUTHORIZATION.search(value)
            or _SECRET_ASSIGNMENT.search(value)
            or _PRIVATE_KEY_MARKER.search(value)
        )
    return False


def sanitize_posting(
    posting: DiscoveredPosting, *, retained_fields: frozenset[str]
) -> SanitizedPosting:
    """Return a persistence-safe posting or quarantine it before processing."""
    if len(posting.raw_text.encode("utf-8")) > MAX_POSTING_TEXT_BYTES:
        raise QuarantinedPosting("posting text exceeds 1 MiB", external_id=posting.external_id)
    if any(
        contains_secret_material(value)
        for value in (posting.raw_text, posting.raw_payload, posting.title, posting.company)
        if value is not None
    ):
        raise QuarantinedPosting(
            "posting contains secret material", external_id=posting.external_id
        )

    validate_persisted_json(posting.raw_payload, context="posting payload")
    redacted_text = redact(posting.raw_text)
    payload = {
        key: _sanitize_json(posting.raw_payload[key])
        for key in sorted(retained_fields & posting.raw_payload.keys())
        if not is_secret_field(key)
    }
    return SanitizedPosting(
        external_id=posting.external_id,
        canonical_url=_clean_url(posting.canonical_url),
        direct_url=_clean_url(posting.direct_url) if posting.direct_url else None,
        title=redact(posting.title) if posting.title else None,
        company=redact(posting.company) if posting.company else None,
        redacted_text=redacted_text,
        normalized_text="\n".join(line.rstrip() for line in redacted_text.splitlines()).strip(),
        sanitized_payload=payload,
        original_content_hash=_content_hash(
            cast(JsonValue, {"text": posting.raw_text, "payload": posting.raw_payload})
        ),
        stored_content_hash=_content_hash(
            cast(JsonValue, {"text": redacted_text, "payload": payload})
        ),
        fetched_at=posting.fetched_at,
    )


def _sanitize_json(value: JsonValue) -> JsonValue:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list | tuple):
        return [_sanitize_json(item) for item in value]
    if isinstance(value, dict):
        return {
            key: _sanitize_json(item)
            for key, item in value.items()
            if not is_secret_field(key) and not key.casefold().startswith("utm_")
        }
    return value


def _clean_url(value: str) -> str:
    try:
        parts = urlsplit(value)
    except ValueError:
        raise UnsafeSourceUrl("source URL is invalid") from None
    if parts.scheme.casefold() not in {"http", "https"} or not parts.netloc:
        raise UnsafeSourceUrl("source URL must be absolute HTTP(S)")
    if parts.username is not None or parts.password is not None:
        raise UnsafeSourceUrl("URL userinfo is prohibited")
    try:
        if parts.hostname is None:
            raise UnsafeSourceUrl("source URL requires a host")
        _ = parts.port
    except ValueError:
        raise UnsafeSourceUrl("source URL is invalid") from None
    safe_query = [
        (key, redact(item))
        for key, item in parse_qsl(parts.query, keep_blank_values=True)
        if not key.casefold().startswith("utm_") and not is_secret_field(key)
    ]
    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path,
            urlencode(sorted(safe_query)),
            "",
        )
    )


def _content_hash(value: JsonValue) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(encoded.encode()).hexdigest()
