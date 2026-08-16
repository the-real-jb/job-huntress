"""Stable content hashes for deterministic analysis records."""

import json
from hashlib import sha256
from typing import Any


def canonical_json_hash(value: Any) -> str:
    """Return a SHA-256 digest for a canonical JSON representation of ``value``."""
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return sha256(encoded.encode()).hexdigest()
