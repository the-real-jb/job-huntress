from app.cli import main

POSTING = """AI Quality Engineer
Right Skale - Charlotte, NC
Hybrid. W2 contract. Rate: $75/hr
LLM evaluation, RAG validation, hallucination testing. Playwright, API testing, CI/CD.
Fintech client in a SOC 2 environment.
"""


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


def test_followups_due_runs_with_no_applied_jobs(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert main(["followups", "--due"]) == 0
