"""Complete offline recruiter-console walkthrough and persistence gate."""

import json
import socket

import pytest
from typer.testing import CliRunner

from app.cli import app


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def cli_env(tmp_path, monkeypatch) -> dict[str, str]:
    database_url = f"sqlite:///{tmp_path}/console.db"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return {"DATABASE_URL": database_url, "DATA_DIR": str(tmp_path)}


@pytest.fixture
def no_network(monkeypatch) -> None:
    def fail_network(*args, **kwargs):
        raise AssertionError("the offline recruiter walkthrough attempted network access")

    monkeypatch.setattr(socket, "create_connection", fail_network)
    monkeypatch.setattr(socket.socket, "connect", fail_network)
    monkeypatch.setenv("LLM_PROVIDER", "disabled")
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "test-disabled")


def build_runner_with_same_database(cli_env: dict[str, str]) -> CliRunner:
    assert cli_env["DATABASE_URL"].startswith("sqlite:///")
    return CliRunner()


def test_complete_offline_recruiter_walkthrough(runner, cli_env, no_network) -> None:
    assert runner.invoke(app, ["demo", "reset", "--yes"]).exit_code == 0
    first = runner.invoke(app, ["scan", "run", "--source", "demo", "--format", "json"])
    assert json.loads(first.stdout)["data"]["counts"]["new"] == 3

    queue = runner.invoke(app, ["review", "--format", "json"])
    assert [row["grade"] for row in json.loads(queue.stdout)["data"]] == ["A", "B", "D"]

    reviewed = runner.invoke(app, ["jobs", "status", "demo-a", "reviewed", "--format", "json"])
    assert reviewed.exit_code == 0

    second = runner.invoke(app, ["scan", "run", "--source", "demo", "--format", "json"])
    assert json.loads(second.stdout)["data"]["counts"]["unchanged"] == 3

    fresh = build_runner_with_same_database(cli_env)
    shown = fresh.invoke(app, ["jobs", "show", "demo-a", "--format", "json"])
    assert json.loads(shown.stdout)["data"]["status"] == "reviewed"
