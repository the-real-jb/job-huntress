import json
import re
from typing import cast
from urllib.parse import parse_qsl, urlsplit

from pydantic import JsonValue as JsonValue

from app.security.secret_fields import is_secret_field

MAX_CANONICAL_JSON_BYTES = 2 * 1024 * 1024
ENVIRONMENT_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")


class UnsafePersistedValue(Exception):
    """Raised when JSON is unsafe to retain at a persistence boundary."""


def _reject_unsafe_url(value: str, *, context: str) -> None:
    try:
        parsed = urlsplit(value)
    except ValueError:
        if "://" in value or value.startswith("//"):
            raise UnsafePersistedValue(f"{context} contains an unsafe URL") from None
        return
    if not parsed.netloc:
        return
    if parsed.username is not None or parsed.password is not None:
        raise UnsafePersistedValue(f"{context} contains URL userinfo")
    if any(is_secret_field(name) for name, _ in parse_qsl(parsed.query, keep_blank_values=True)):
        raise UnsafePersistedValue(f"{context} contains a secret URL query key")


def _reject_environment_references(value: JsonValue, *, context: str) -> None:
    if not isinstance(value, dict):
        raise UnsafePersistedValue(f"{context} contains invalid environment references")
    for name in value.values():
        if not isinstance(name, str) or ENVIRONMENT_NAME.fullmatch(name) is None:
            raise UnsafePersistedValue(f"{context} contains invalid environment references")


def _reject_unsafe_tree(
    value: JsonValue,
    *,
    context: str,
    allow_env_refs: bool,
    at_root: bool = True,
) -> None:
    if isinstance(value, dict):
        for name, child in value.items():
            if not isinstance(name, str):
                raise UnsafePersistedValue(f"{context} contains a non-string JSON key")
            if at_root and allow_env_refs and name == "env_refs":
                _reject_environment_references(child, context=context)
                continue
            if is_secret_field(name):
                raise UnsafePersistedValue(f"{context} contains a secret-like field")
            _reject_unsafe_tree(
                child,
                context=context,
                allow_env_refs=False,
                at_root=False,
            )
        return
    if isinstance(value, list):
        for child in value:
            _reject_unsafe_tree(
                child,
                context=context,
                allow_env_refs=False,
                at_root=False,
            )
        return
    if isinstance(value, str):
        _reject_unsafe_url(value, context=context)
        return
    if value is not None and not isinstance(value, int | float | bool):
        raise UnsafePersistedValue(f"{context} contains a non-JSON value")


def validate_persisted_json(value: JsonValue, *, context: str) -> JsonValue:
    """Return a canonical copy after enforcing the shared persistence policy."""
    try:
        _reject_unsafe_tree(value, context=context, allow_env_refs=context == "config")
        encoded = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
    except UnsafePersistedValue:
        raise
    except (RecursionError, TypeError, ValueError):
        raise UnsafePersistedValue(f"{context} contains invalid JSON") from None
    if len(encoded) > MAX_CANONICAL_JSON_BYTES:
        raise UnsafePersistedValue(f"{context} exceeds canonical JSON limit")
    return cast(JsonValue, json.loads(encoded))
