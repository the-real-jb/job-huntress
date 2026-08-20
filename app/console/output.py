"""Stream-safe human and machine output helpers."""

import json
import sys

import typer
from rich.console import Console
from rich.pretty import Pretty

from app.console.schemas import OutputEnvelope, OutputFormat
from app.security.persisted_value_policy import JsonValue


def emit(command: str, data: JsonValue, output_format: OutputFormat, *, no_color: bool) -> None:
    """Write data to stdout in the requested stable format."""
    if output_format is OutputFormat.JSON:
        typer.echo(_serialized_envelope(command, data))
        return
    if output_format is OutputFormat.JSONL:
        rows = data if isinstance(data, list) else [data]
        for row in rows:
            typer.echo(_serialized_envelope(command, row))
        return
    Console(file=sys.stdout, no_color=no_color, soft_wrap=True).print(Pretty(data))


def emit_human(message: str, *, no_color: bool) -> None:
    """Write a legacy human-readable line without interpreting its markup."""
    Console(file=sys.stdout, no_color=no_color, soft_wrap=True).print(message, markup=False)


def emit_error(message: str, *, no_color: bool) -> None:
    """Keep diagnostics off stdout so machine output stays parseable."""
    Console(file=sys.stderr, no_color=no_color, soft_wrap=True).print(message, markup=False)


def _serialized_envelope(command: str, data: JsonValue) -> str:
    envelope = OutputEnvelope(command=command, data=data)
    return json.dumps(envelope.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
