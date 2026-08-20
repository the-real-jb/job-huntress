"""Stable public schemas for console output."""

from enum import Enum
from typing import Literal

from pydantic import BaseModel, JsonValue


class OutputFormat(str, Enum):
    HUMAN = "human"
    JSON = "json"
    JSONL = "jsonl"


class OutputEnvelope(BaseModel):
    schema_version: Literal["1"] = "1"
    command: str
    data: JsonValue
