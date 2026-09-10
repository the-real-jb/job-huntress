"""Real-terminal coverage for the guided review loop."""

import errno
import os
import pty
import select as select_module
import subprocess
import sys
import time
from collections.abc import Mapping
from subprocess import CompletedProcess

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
def cli_env(tmp_path, monkeypatch) -> dict[str, str]:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/console.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_PROVIDER", "disabled")
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "test-disabled")
    return dict(os.environ)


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


def _read_available(master_fd: int) -> bytes:
    try:
        return os.read(master_fd, 4096)
    except OSError as exc:
        if exc.errno == errno.EIO:
            return b""
        raise


def read_pty_until_exit(
    master_fd: int, process: subprocess.Popen[bytes], timeout_seconds: int,
) -> bytes:
    deadline = time.monotonic() + timeout_seconds
    chunks: list[bytes] = []
    while time.monotonic() < deadline:
        remaining = max(0.0, deadline - time.monotonic())
        ready, _, _ = select_module.select([master_fd], [], [], min(0.1, remaining))
        if ready:
            chunk = _read_available(master_fd)
            if chunk:
                chunks.append(chunk)
        if process.poll() is not None:
            while select_module.select([master_fd], [], [], 0)[0]:
                chunk = _read_available(master_fd)
                if not chunk:
                    break
                chunks.append(chunk)
            return b"".join(chunks)
    process.terminate()
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)
    pytest.fail(f"huntress review timed out after {timeout_seconds} seconds")


def run_huntress_in_pty(
    args: list[str],
    *,
    environment: Mapping[str, str],
    input_lines: tuple[str, ...],
    timeout_seconds: int,
) -> CompletedProcess[str]:
    master_fd, slave_fd = pty.openpty()
    process = subprocess.Popen(
        [sys.executable, "-m", "app", *args],
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        env=dict(environment),
        text=False,
    )
    os.close(slave_fd)
    try:
        for line in input_lines:
            os.write(master_fd, f"{line}\n".encode())
        output = read_pty_until_exit(master_fd, process, timeout_seconds)
    finally:
        os.close(master_fd)
    return CompletedProcess(process.args, process.returncode, output.decode(errors="replace"), "")


def test_review_over_real_pty_marks_top_lead_reviewed(
    runner: CliRunner, cli_env: dict[str, str],
) -> None:
    scan_demo(runner)

    result = run_huntress_in_pty(
        ["review"], environment=cli_env, input_lines=("reviewed", "quit"), timeout_seconds=10
    )

    assert result.returncode == 0, result.stdout
    assert "Action" in result.stdout
    assert load_demo_lead("demo-a").status is ApplicationStatus.REVIEWED
