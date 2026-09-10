import json

import pytest
import typer
from typer.testing import CliRunner

from app.cli import app, main

POSTING = """AI Quality Engineer
Right Skale - Charlotte, NC
Hybrid. W2 contract. Rate: $75/hr
LLM evaluation, RAG validation, hallucination testing. Playwright, API testing, CI/CD.
"""


def configure_test_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/console.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_PROVIDER", "disabled")
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "test-disabled")
    monkeypatch.setenv("IMAP_HOST", "")
    monkeypatch.setenv("IMAP_PORT", "993")
    monkeypatch.setenv("IMAP_USER", "")
    monkeypatch.setenv("IMAP_PASSWORD", "")
    monkeypatch.setenv("IMAP_FOLDER", "INBOX")


def test_help_lists_new_groups_and_flat_aliases():
    result = CliRunner().invoke(app, ["--help"])

    assert result.exit_code == 0
    for name in (
        "scan",
        "jobs",
        "review",
        "demo",
        "ingest",
        "score",
        "packet",
        "list",
        "status",
        "followups",
        "export",
        "scan-inbox",
    ):
        assert name in result.stdout


def test_help_does_not_initialize_database(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("database initialization on --help")

    monkeypatch.setattr("app.console.runtime.create_engine_for", fail_if_called)

    result = CliRunner().invoke(app, ["--help"])

    assert result.exit_code == 0


def test_programmatic_main_keeps_legacy_return_contract(tmp_path, monkeypatch):
    configure_test_environment(tmp_path, monkeypatch)

    assert main(["followups", "--due"]) == 0
    assert main(["packet", "--job-id", "missing"]) == 1


def test_imap_scan_is_available_under_nested_and_root_compatibility_commands(tmp_path, monkeypatch):
    configure_test_environment(tmp_path, monkeypatch)

    assert main(["scan", "inbox"]) == 1
    assert main(["scan-inbox"]) == 1


@pytest.mark.parametrize("output_format", ["json", "jsonl"])
def test_machine_formats_emit_a_parseable_envelope_without_prompting(
    output_format, tmp_path, monkeypatch
):
    """Protect the real shell boundary from human text, ANSI, and prompts."""
    configure_test_environment(tmp_path, monkeypatch)
    posting_path = tmp_path / "posting.txt"
    posting_path.write_text(POSTING)

    def unexpected_prompt(*args, **kwargs):
        raise AssertionError("machine output must not prompt")

    monkeypatch.setattr(typer, "prompt", unexpected_prompt)

    result = CliRunner().invoke(
        app,
        ["--format", output_format, "--no-color", "ingest", "--file", str(posting_path)],
    )

    assert result.exit_code == 0
    assert result.stderr == ""
    assert "\x1b[" not in result.stdout
    assert "Job " not in result.stdout
    assert "Password" not in result.stdout
    envelope = json.loads(result.stdout)
    assert envelope["schema_version"] == "1"
    assert envelope["command"] == "ingest"
    assert envelope["data"]["role_title"] == "AI Quality Engineer"


@pytest.mark.parametrize("output_format", ["json", "jsonl"])
def test_machine_formats_keep_callback_diagnostics_off_stdout_without_prompting(
    output_format, tmp_path, monkeypatch
):
    """Protect the shell from corrupting machine output when a callback fails."""
    configure_test_environment(tmp_path, monkeypatch)

    def unexpected_prompt(*args, **kwargs):
        raise AssertionError("machine output must not prompt")

    monkeypatch.setattr(typer, "prompt", unexpected_prompt)

    result = CliRunner().invoke(
        app,
        ["--format", output_format, "--no-color", "packet", "--job-id", "missing"],
    )

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "missing" in result.stderr
    assert "\x1b[" not in result.stderr
    assert "Password" not in result.stderr
