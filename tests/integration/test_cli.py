import pytest

from app.cli import main

POSTING = """AI Quality Engineer
Right Skale - Charlotte, NC
Hybrid. W2 contract. Rate: $75/hr
LLM evaluation, RAG validation, hallucination testing. Playwright, API testing, CI/CD.
Fintech client in a SOC 2 environment.
"""


@pytest.fixture(autouse=True)
def _no_llm_api_keys(monkeypatch):
    """`main()` builds `Settings()` from the real environment (no
    `_env_file=None` override, unlike the `settings` fixture in
    conftest.py), so a developer with a real key in `.env` would otherwise
    have these tests make live, billed LLM calls. Stripping both provider
    keys keeps the CLI suite hermetic and proves the "runs with no API key"
    guarantee rather than relying on the local machine happening to have
    none configured.
    """
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


def _write_posting(tmp_path):
    path = tmp_path / "job.txt"
    path.write_text(POSTING)
    return path


def test_ingest_file_prints_score_and_returns_zero(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    code = main(["ingest", "--file", str(_write_posting(tmp_path))])
    output = capsys.readouterr().out
    assert code == 0
    assert "Grade" in output


def test_list_filters_by_status(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    main(["ingest", "--file", str(_write_posting(tmp_path))])
    capsys.readouterr()
    assert main(["list", "--status", "new"]) == 0
    assert "AI Quality Engineer" in capsys.readouterr().out


def test_packet_command_writes_a_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    main(["ingest", "--file", str(_write_posting(tmp_path))])
    job_id = capsys.readouterr().out.split("Job ")[1].split()[0].strip(":")
    assert main(["packet", "--job-id", job_id]) == 0
    assert "application-packet.md" in capsys.readouterr().out


def test_unknown_job_id_returns_nonzero(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert main(["packet", "--job-id", "nope"]) == 1


def test_ingest_url_failure_tells_user_to_paste(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    code = main(["ingest", "--url", "https://nonexistent.invalid/job/1"])
    assert code == 1
    assert "paste" in capsys.readouterr().err.lower()


def test_database_permissions_error_prints_actionable_message_not_a_traceback(
    tmp_path, monkeypatch, capsys
):
    """A genuinely unsafe path (here, a database filename that is a symlink
    pointing outside the data directory -- not self-healable, since it is
    not a mode problem) must surface as a clear, non-zero-exit CLI message
    naming the path, not a raw stack trace.
    """
    data_dir = tmp_path / "data"
    data_dir.mkdir(mode=0o700)
    target = tmp_path / "outside-target.db"
    target.touch(mode=0o600)
    (data_dir / "cli.db").symlink_to(target)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{data_dir}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(data_dir))

    code = main(["ingest", "--file", str(_write_posting(tmp_path))])

    err = capsys.readouterr().err
    assert code == 1
    assert "Traceback" not in err
    assert str(data_dir) in err


def test_followups_due_runs_with_no_applied_jobs(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert main(["followups", "--due"]) == 0


def _ingest_job_id(tmp_path, capsys, role_title: str) -> str:
    # `import_and_score` dedupes on (company, role_title, source_url), so
    # each ingested posting in a multi-lead test needs a distinct title --
    # otherwise the second/third "ingest" just returns the first lead.
    posting = POSTING.replace("AI Quality Engineer", role_title, 1)
    path = tmp_path / f"{role_title}.txt"
    path.write_text(posting)
    main(["ingest", "--file", str(path)])
    return capsys.readouterr().out.split("Job ")[1].split(":")[0]


def test_followups_lists_applied_and_follow_up_due_but_not_terminal(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    applied_id = _ingest_job_id(tmp_path, capsys, "Applied Engineer")
    for target in ("reviewed", "apply_now", "drafted", "applied"):
        assert main(["status", "--job-id", applied_id, "--set", target]) == 0
    capsys.readouterr()

    due_id = _ingest_job_id(tmp_path, capsys, "Follow Up Due Engineer")
    for target in ("reviewed", "apply_now", "drafted", "applied", "follow_up_due"):
        assert main(["status", "--job-id", due_id, "--set", target]) == 0
    capsys.readouterr()

    rejected_id = _ingest_job_id(tmp_path, capsys, "Rejected Engineer")
    for target in ("reviewed", "apply_now", "drafted", "applied", "rejected"):
        assert main(["status", "--job-id", rejected_id, "--set", target]) == 0
    capsys.readouterr()

    assert main(["followups"]) == 0
    output = capsys.readouterr().out
    assert applied_id in output
    assert due_id in output
    assert rejected_id not in output
