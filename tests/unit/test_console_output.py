import json

from app.console.output import emit
from app.console.schemas import OutputFormat


def test_json_envelope_is_stable_and_has_no_ansi(capsys):
    emit("test.command", {"b": 2, "a": 1}, OutputFormat.JSON, no_color=True)

    raw = capsys.readouterr().out

    assert "\x1b[" not in raw
    assert json.loads(raw) == {
        "schema_version": "1",
        "command": "test.command",
        "data": {"a": 1, "b": 2},
    }


def test_jsonl_emits_one_envelope_per_row(capsys):
    emit("test.rows", [{"id": "one"}, {"id": "two"}], OutputFormat.JSONL, no_color=True)

    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    assert rows == [
        {"schema_version": "1", "command": "test.rows", "data": {"id": "one"}},
        {"schema_version": "1", "command": "test.rows", "data": {"id": "two"}},
    ]
