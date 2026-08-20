"""Console tests for job list, detail, and shared status callbacks."""

import json

import pytest
from sqlmodel import Session, select
from typer.testing import CliRunner

from app.cli import app
from app.domain.enums import ApplicationStatus
from app.tracker.models import JobLead
from app.tracker.recruiter_models import JobLeadSourceLink, SourcePosting


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/console.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return tmp_path


def _scan_demo(runner: CliRunner) -> str:
    result = runner.invoke(app, ["scan", "run", "--source", "demo", "--format", "json"])
    assert result.exit_code == 0, result.stderr
    from app.config.settings import Settings
    from app.console.runtime import ConsoleContext

    with Session(ConsoleContext(Settings()).engine) as session:
        lead = session.exec(select(JobLead).order_by(JobLead.id)).first()
        assert lead is not None
        return lead.id


def test_jobs_list_and_show_emit_machine_details(runner, cli_env) -> None:
    """Replacing query projections with old JobRepository rows would lose source provenance."""
    job_id = _scan_demo(runner)

    listed = runner.invoke(app, ["jobs", "list", "--format", "json"])
    shown = runner.invoke(app, ["jobs", "show", job_id, "--format", "json"])

    assert listed.exit_code == 0
    assert shown.exit_code == 0
    assert json.loads(listed.stdout)["command"] == "jobs.list"
    detail = json.loads(shown.stdout)["data"]
    assert detail["id"] == job_id
    assert detail["source_id"] == "demo"
    assert detail["finding_provenance"]


def test_unlinked_imap_stub_is_visible_as_unscored_without_provenance(
    runner, cli_env,
) -> None:
    """Nested listings include legacy inbox stubs without inventing score or evidence."""
    from app.config.settings import Settings
    from app.console.runtime import ConsoleContext

    context = ConsoleContext(Settings())
    with Session(context.engine) as session:
        stub = JobLead(
            source="linkedin",
            source_url="https://www.linkedin.com/jobs/view/123",
            role_title="LLM Evaluation Consultant",
            company="Acme",
            description_raw="",
            description_clean="",
        )
        session.add(stub)
        session.commit()
        stub_id = stub.id

    listed = runner.invoke(app, ["jobs", "list", "--format", "json"])
    shown = runner.invoke(app, ["jobs", "show", stub_id, "--format", "json"])
    human = runner.invoke(app, ["jobs", "list"])
    review = runner.invoke(app, ["review", "--format", "json"])

    assert listed.exit_code == 0, listed.stderr
    row = next(item for item in json.loads(listed.stdout)["data"] if item["id"] == stub_id)
    assert row["scoring_status"] == "unscored"
    assert row["provenance_status"] == "absent"
    assert row["source_external_id"] is None
    assert row["grade"] is None
    assert row["score"] is None
    assert shown.exit_code == 0, shown.stderr
    detail = json.loads(shown.stdout)["data"]
    assert detail["scoring_status"] == "unscored"
    assert detail["provenance_status"] == "absent"
    assert detail["snapshot_id"] is None
    assert detail["snapshot_hash"] is None
    assert detail["finding_provenance"] == []
    assert human.exit_code == 0
    assert stub_id in human.stdout
    assert "unscored" in human.stdout
    assert stub_id not in {item["job_id"] for item in json.loads(review.stdout)["data"]}


def test_linked_scoreless_job_renders_unscored_instead_of_fabricated_zero(
    runner, cli_env,
) -> None:
    job_id = _scan_demo(runner)
    from app.config.settings import Settings
    from app.console.runtime import ConsoleContext

    with Session(ConsoleContext(Settings()).engine) as session:
        lead = session.get(JobLead, job_id)
        assert lead is not None
        lead.fit_score = None
        lead.fit_grade = None
        lead.risk_level = None
        session.add(lead)
        session.commit()

    listed = runner.invoke(app, ["jobs", "list"])
    shown = runner.invoke(app, ["jobs", "show", job_id])
    machine = runner.invoke(app, ["jobs", "show", job_id, "--format", "json"])

    assert listed.exit_code == 0
    assert shown.exit_code == 0
    assert "unscored" in listed.stdout
    assert "unscored" in shown.stdout
    assert "0/100" not in shown.stdout
    detail = json.loads(machine.stdout)["data"]
    assert detail["scoring_status"] == "unscored"
    assert detail["provenance_status"] == "present"


def test_jobs_status_and_flat_status_share_workflow(runner, cli_env) -> None:
    """A callback that bypasses the workflow would miss its audit and outbox records."""
    job_id = _scan_demo(runner)

    nested = runner.invoke(app, ["jobs", "status", job_id, "reviewed", "--format", "json"])
    flat = runner.invoke(
        app,
        ["status", "--job-id", job_id, "--set", "apply_now", "--format", "json"],
    )

    assert nested.exit_code == 0, nested.stderr
    assert flat.exit_code == 0, flat.stderr
    from app.config.settings import Settings
    from app.console.runtime import ConsoleContext

    with Session(ConsoleContext(Settings()).engine) as session:
        assert session.get(JobLead, job_id).status is ApplicationStatus.APPLY_NOW


def test_flat_status_resolves_aliases_and_retains_legacy_status(runner, cli_env) -> None:
    """Direct aliases would fail, while a changed projection would lose legacy status JSON."""
    _scan_demo(runner)
    from app.config.settings import Settings
    from app.console.runtime import ConsoleContext

    with Session(ConsoleContext(Settings()).engine) as session:
        link = session.exec(
            select(JobLeadSourceLink).order_by(JobLeadSourceLink.job_lead_id)
        ).first()
        assert link is not None
        posting = session.get(SourcePosting, link.source_posting_id)
        assert posting is not None
        source_alias = f"{posting.source_definition_id}:{posting.external_id}"

    source_result = runner.invoke(
        app,
        ["status", "--job-id", source_alias, "--set", "reviewed", "--format", "json"],
    )
    external_result = runner.invoke(
        app,
        ["status", "--job-id", posting.external_id, "--set", "apply_now", "--format", "json"],
    )

    assert source_result.exit_code == 0, source_result.stderr
    assert external_result.exit_code == 0, external_result.stderr
    assert json.loads(source_result.stdout)["data"]["status"] == "reviewed"
    assert json.loads(external_result.stdout)["data"]["status"] == "apply_now"


def test_scan_run_rejects_conflicting_selectors(runner, cli_env) -> None:
    """Selecting two source scopes must fail instead of silently scanning an accidental superset."""
    result = runner.invoke(app, ["scan", "run", "--source", "demo", "--all"])

    assert result.exit_code == 2
