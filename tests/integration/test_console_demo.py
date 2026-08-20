"""Console tests for the non-networked demo scan and guarded reset commands."""

import json

import pytest
from sqlmodel import Session, select
from typer.testing import CliRunner

from app.cli import app
from app.tracker.models import JobLead
from app.tracker.recruiter_models import SourcePosting


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/console.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return tmp_path


def _scan_demo(runner: CliRunner) -> None:
    result = runner.invoke(app, ["scan", "run", "--source", "demo", "--format", "json"])
    assert result.exit_code == 0, result.stderr


def test_scan_run_json_is_one_parseable_document(runner, cli_env) -> None:
    """Human table rendering or progress text must never corrupt JSON scan output."""
    result = runner.invoke(app, ["scan", "run", "--source", "demo", "--format", "json"])

    assert result.exit_code == 0
    envelope = json.loads(result.stdout)
    assert envelope["command"] == "scan.run"
    assert envelope["data"]["counts"]["new"] == 3


def test_demo_reset_never_deletes_manual_leads(runner, cli_env) -> None:
    """Changing reset selection to all leads would lose manually added work."""
    _scan_demo(runner)
    from app.config.settings import Settings
    from app.console.runtime import ConsoleContext

    context = ConsoleContext(Settings())
    with Session(context.engine) as session:
        manual = JobLead(source="manual", description_raw="manual", description_clean="manual")
        session.add(manual)
        session.commit()
        manual_id = manual.id

    result = runner.invoke(app, ["demo", "reset", "--yes", "--format", "json"])

    assert result.exit_code == 0, result.stderr
    with Session(context.engine) as session:
        assert session.get(JobLead, manual_id) is not None
        assert session.exec(select(SourcePosting)).all() == []


def test_demo_reset_human_non_tty_requires_yes_without_prompt(runner, cli_env, monkeypatch) -> None:
    """A piped reset must not hang waiting for confirmation or mutate data."""
    _scan_demo(runner)
    monkeypatch.setattr("app.console.demo_commands.is_real_tty", lambda: False)

    result = runner.invoke(app, ["demo", "reset"])

    assert result.exit_code == 2
    assert "--yes" in result.stderr
    from app.config.settings import Settings
    from app.console.runtime import ConsoleContext

    with Session(ConsoleContext(Settings()).engine) as session:
        assert len(session.exec(select(SourcePosting)).all()) == 3
