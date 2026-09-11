"""Machine-safe and read-only review command behavior."""

import json

import pytest
from sqlmodel import Session, select
from typer.testing import CliRunner

from app.cli import app
from app.domain.enums import ApplicationStatus
from app.tracker.models import JobLead
from app.tracker.recruiter_models import JobLeadSourceLink, SourcePosting


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/console.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_PROVIDER", "disabled")
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "test-disabled")
    return tmp_path


def scan_demo(runner: CliRunner) -> None:
    result = runner.invoke(app, ["scan", "run", "--source", "demo", "--format", "json"])
    assert result.exit_code == 0, result.stderr


def load_demo_lead(external_id: str) -> JobLead:
    from app.config.settings import Settings
    from app.console.runtime import ConsoleContext

    with Session(ConsoleContext(Settings()).engine) as session:
        posting = session.exec(select(SourcePosting).where(
            SourcePosting.source_definition_id == "demo",
            SourcePosting.external_id == external_id,
        )).one()
        link = session.exec(select(JobLeadSourceLink).where(
            JobLeadSourceLink.source_posting_id == posting.id
        )).one()
        lead = session.get(JobLead, link.job_lead_id)
        assert lead is not None
        session.expunge(lead)
        return lead


def mark_demo_lead_unscored(external_id: str) -> None:
    from app.config.settings import Settings
    from app.console.runtime import ConsoleContext

    with Session(ConsoleContext(Settings()).engine) as session:
        posting = session.exec(select(SourcePosting).where(
            SourcePosting.source_definition_id == "demo",
            SourcePosting.external_id == external_id,
        )).one()
        link = session.exec(select(JobLeadSourceLink).where(
            JobLeadSourceLink.source_posting_id == posting.id
        )).one()
        lead = session.get(JobLead, link.job_lead_id)
        assert lead is not None
        lead.fit_grade = None
        lead.fit_score = None
        lead.risk_level = None
        session.add(lead)
        session.commit()


@pytest.mark.parametrize("output_format", ["json", "jsonl"])
def test_review_machine_output_never_prompts(
    runner: CliRunner, cli_env, monkeypatch, output_format: str,
) -> None:
    scan_demo(runner)
    monkeypatch.setattr(
        "builtins.input", lambda _: pytest.fail(f"{output_format.upper()} review prompted")
    )
    monkeypatch.setattr(
        "typer.prompt", lambda *args, **kwargs: pytest.fail(
            f"{output_format.upper()} review prompted"
        ),
    )

    result = runner.invoke(app, ["review", "--format", output_format], input=None)

    assert result.exit_code == 0, result.stderr
    documents = [json.loads(line) for line in result.stdout.splitlines()]
    assert all(document["command"] == "review.queue" for document in documents)
    rows = (
        documents[0]["data"]
        if output_format == "json"
        else [document["data"] for document in documents]
    )
    assert [row["grade"] for row in rows] == ["A", "B", "D"]


@pytest.mark.parametrize("output_format", [None, "json", "jsonl"])
def test_review_excludes_scoreless_stub_without_breaking_any_output_mode(
    runner: CliRunner, cli_env, monkeypatch, output_format: str | None,
) -> None:
    scan_demo(runner)
    mark_demo_lead_unscored("demo-b")
    monkeypatch.setattr("app.console.review_commands.is_real_tty", lambda: False)
    monkeypatch.setattr(
        "typer.prompt", lambda *args, **kwargs: pytest.fail("scoreless review prompted")
    )
    args = ["review"] if output_format is None else ["review", "--format", output_format]

    result = runner.invoke(app, args, input=None)

    assert result.exit_code == 0, result.stderr
    if output_format is None:
        assert "demo · demo-a" in result.stdout
        assert "demo · demo-b" not in result.stdout
        assert "demo · demo-d" in result.stdout
        return
    documents = [json.loads(line) for line in result.stdout.splitlines()]
    rows = (
        documents[0]["data"]
        if output_format == "json"
        else [document["data"] for document in documents]
    )
    assert [row["source_external_id"] for row in rows] == ["demo-a", "demo-d"]


def test_review_human_non_tty_never_prompts(runner: CliRunner, cli_env, monkeypatch) -> None:
    scan_demo(runner)
    monkeypatch.setattr("app.console.review_commands.is_real_tty", lambda: False)
    monkeypatch.setattr(
        "typer.prompt", lambda *args, **kwargs: pytest.fail("human non-TTY review prompted")
    )

    result = runner.invoke(app, ["review"])

    assert result.exit_code == 0, result.stderr
    assert "reviewed" not in result.stdout.casefold()
    assert load_demo_lead("demo-a").status is ApplicationStatus.NEW


def test_review_read_only_output_contains_each_decision_input(
    runner: CliRunner, cli_env, monkeypatch,
) -> None:
    scan_demo(runner)
    monkeypatch.setattr("app.console.review_commands.is_real_tty", lambda: False)

    result = runner.invoke(app, ["review", "--no-color"])

    assert result.exit_code == 0, result.stderr
    output = result.stdout
    assert "demo · demo-a" in output
    assert "Snapshot" in output
    assert "Right Skale" in output
    assert "Score" in output and "Grade" in output
    assert "Breakdown" in output
    assert "Matched skills" in output
    assert "Missing skills" in output
    assert "Red flags" in output
    assert "Resume variant" in output
    assert "Posting excerpt" in output
