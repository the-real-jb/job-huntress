"""Console tests for the non-networked demo scan and guarded reset commands."""

import json
from datetime import UTC, datetime

import pytest
from sqlmodel import Session, select
from typer.testing import CliRunner

from app.cli import app
from app.tracker.models import JobLead
from app.tracker.recruiter_models import (
    ScanInvocation,
    SourceDefinition,
    SourcePosting,
    SourceSubscription,
)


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


def test_mixed_source_scan_emits_partial_json_and_exits_three(
    runner, cli_env, monkeypatch,
) -> None:
    """A successful source plus a failed source is neither full success nor total failure."""
    from app.config.settings import Settings
    from app.console import runtime
    from app.console.runtime import ConsoleContext
    from app.services.demo_source import ensure_demo_source
    from app.sources.contracts import SourceCapabilities
    from app.sources.registry import ConnectorRegistry

    now = datetime(2026, 8, 20, tzinfo=UTC)

    class FailingConnector:
        source_id = "cli-failing"
        version = "1"
        config_schema_version = "1"
        capabilities = SourceCapabilities()

        def scan_safely(self, request, checkpoint, policy):
            del request, checkpoint, policy
            raise RuntimeError("connector unavailable")

    class MixedRegistry(ConnectorRegistry):
        def __init__(self) -> None:
            super().__init__()
            self.register(FailingConnector())

    context = ConsoleContext(Settings())
    ensure_demo_source(context.uow_factory, now=now)
    with context.uow_factory() as uow:
        uow.sources.add_definition(SourceDefinition(
            id="cli-failing",
            adapter_kind="cli-failing",
            adapter_version="1",
            config_schema_version="1",
            display_name="CLI failing",
            credibility_tier="official_board",
            access_method="demo",
            enabled=True,
            policy_reviewed_at=now,
        ))
        uow.sources.add_subscription(SourceSubscription(
            id="cli-failing-default",
            source_definition_id="cli-failing",
            name="CLI failing",
            enabled=True,
        ))
        uow.commit()
    monkeypatch.setattr(runtime, "ConnectorRegistry", MixedRegistry)

    result = runner.invoke(app, ["scan", "run", "--all", "--format", "json"])

    assert result.exit_code == 3
    assert result.stderr == ""
    envelope = json.loads(result.stdout)
    assert envelope["command"] == "scan.run"
    assert envelope["data"]["status"] == "partial"
    assert {row["status"] for row in envelope["data"]["runs"]} == {"succeeded", "failed"}
    with Session(context.engine) as session:
        assert session.exec(select(ScanInvocation)).one().status == "partial"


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
