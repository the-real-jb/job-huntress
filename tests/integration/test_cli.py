from pathlib import Path

import pytest

from app.cli import main
from app.tracker.migrations import (
    DatabaseConnectionError,
    DatabaseIntegrityError,
    DatabasePragmaError,
    LegacyAdoptionUnsupported,
    UnknownLegacySchema,
)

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
    have these tests make live, billed LLM calls. Selecting the disabled
    provider and shadowing every key keeps the CLI suite hermetic and proves
    the "runs with no API key" guarantee rather than relying on the local
    machine happening to have none configured.
    """
    monkeypatch.setenv("LLM_PROVIDER", "disabled")
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "test-disabled")
    # Same reasoning, for `scan`'s IMAP settings: a developer's real .env
    # must not leak a real mailbox credential into this suite.
    monkeypatch.setenv("IMAP_HOST", "")
    monkeypatch.setenv("IMAP_PORT", "993")
    monkeypatch.setenv("IMAP_USER", "")
    monkeypatch.setenv("IMAP_PASSWORD", "")
    monkeypatch.setenv("IMAP_FOLDER", "INBOX")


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


def test_ingest_does_not_initialize_optional_llm(tmp_path, monkeypatch, capsys):
    def fail_if_called(settings):
        raise AssertionError("ingest must not initialize an optional LLM provider")

    monkeypatch.setattr("app.console.legacy_commands.get_provider", fail_if_called)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    code = main(["ingest", "--file", str(_write_posting(tmp_path))])

    assert code == 0
    assert "Grade" in capsys.readouterr().out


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


def test_packet_enrich_degrades_to_a_note_with_no_api_key(tmp_path, monkeypatch, capsys):
    """`packet --enrich` is the CLI wiring for the enrichment stream (item 4
    of the fix wave): before this, `generate_enriched_cover_letter` was
    reachable only from its own test. With no API key configured (the
    default in this test module -- see `_no_llm_api_keys`), it must still
    produce an ordinary packet plus a clear note -- never an error, never a
    stack trace, exit code 0 -- the same no-key guarantee every other
    command already makes.
    """
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    main(["ingest", "--file", str(_write_posting(tmp_path))])
    job_id = capsys.readouterr().out.split("Job ")[1].split()[0].strip(":")

    code = main(["packet", "--job-id", job_id, "--enrich"])

    captured = capsys.readouterr()
    assert code == 0
    assert "Traceback" not in captured.err
    packet_path = captured.out.split("Wrote ")[1].splitlines()[0]
    packet_text = Path(packet_path).read_text()
    assert "## Enrichment" in packet_text
    assert "Enrichment unavailable" in packet_text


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


def test_alembic_command_error_prints_actionable_message_not_a_traceback(
    tmp_path, monkeypatch, capsys
):
    """An Alembic `CommandError` (e.g. the `script_location` regression
    fixed alongside this test, or any other migration/config problem) must
    surface as a clean, non-zero-exit CLI message, not a raw stack trace --
    the same treatment `DatabasePermissionsError` already gets.
    """
    from alembic.util.exc import CommandError

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    def _boom(_engine):
        raise CommandError("Path doesn't exist: app/tracker/alembic")

    monkeypatch.setattr("app.console.runtime.init_db", _boom)

    code = main(["ingest", "--file", str(_write_posting(tmp_path))])

    err = capsys.readouterr().err
    assert code == 1
    assert "Traceback" not in err
    assert "Database migration failed" in err


@pytest.mark.parametrize(
    ("error_type", "safe_code"),
    [
        (UnknownLegacySchema, "database_schema_unknown"),
        (LegacyAdoptionUnsupported, "database_backend_unsupported"),
        (DatabaseIntegrityError, "database_integrity"),
        (DatabasePragmaError, "database_safety_configuration"),
        (DatabaseConnectionError, "database_connection"),
    ],
)
def test_main_returns_safe_stable_database_setup_diagnostics(
    tmp_path, monkeypatch, capsys, error_type, safe_code,
):
    """Every deliberate setup failure is handled without echoing its raw message."""
    from app.console import runtime

    secret_url = "postgresql://candidate:actual-secret@private.example/jobs"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    def fail_engine(_settings):
        raise error_type(secret_url)

    monkeypatch.setattr(runtime, "create_engine_for", fail_engine)

    code = main(["followups", "--due"])

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert f"[{safe_code}]" in captured.err
    assert "actual-secret" not in captured.err
    assert "private.example" not in captured.err
    assert "Traceback" not in captured.err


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


def test_default_database_is_reachable_from_a_different_working_directory(
    tmp_path, monkeypatch, capsys
):
    """Regression for the bug where the *default* (unset) `DATABASE_URL`/
    `DATA_DIR` resolved against the process's current working directory,
    so `ingest` from one directory and `list` from another silently landed
    on two different, unrelated SQLite files -- data "disappeared" with no
    warning. This test deliberately does NOT set `DATABASE_URL`/`DATA_DIR`
    (every other test in this module does, which is exactly why the bug
    slipped through the existing suite), so it exercises the real, un-
    overridden default a normal user runs with.

    `app.config.settings.REPO_ROOT` is monkeypatched to a `tmp_path`-backed
    fake repo root so this stays hermetic -- no writes land in the real
    repository's `data/` directory -- while still faithfully reproducing
    the bug: `ingest` and `list` are run from two unrelated, non-repo-root
    working directories, with only the fake repo root held constant.
    """
    fake_repo_root = tmp_path / "fake-repo"
    fake_repo_root.mkdir()
    monkeypatch.setattr("app.config.settings.REPO_ROOT", fake_repo_root)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATA_DIR", raising=False)

    ingest_cwd = tmp_path / "ingest-from-here"
    ingest_cwd.mkdir()
    monkeypatch.chdir(ingest_cwd)
    code = main(["ingest", "--file", str(_write_posting(tmp_path))])
    assert code == 0
    capsys.readouterr()

    list_cwd = tmp_path / "list-from-somewhere-unrelated"
    list_cwd.mkdir()
    monkeypatch.chdir(list_cwd)
    assert main(["list"]) == 0
    assert "AI Quality Engineer" in capsys.readouterr().out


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


# --- scan ------------------------------------------------------------------

_EMAIL_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "emails"


def test_scan_without_credentials_gives_a_clean_message_and_nonzero_exit(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    code = main(["scan-inbox"])

    err = capsys.readouterr().err
    assert code == 1
    assert "Traceback" not in err
    assert "IMAP" in err


def test_scan_missing_credentials_does_not_affect_other_commands(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    assert main(["scan-inbox"]) == 1
    capsys.readouterr()
    assert main(["ingest", "--file", str(_write_posting(tmp_path))]) == 0


class _FakeImapMailSource:
    """Stands in for `app.ingest.email_alerts.ImapMailSource` so this
    suite never opens a socket. `app.cli.main` constructs this exactly
    like the real class (positional host/port/user/password, keyword
    `use_ssl`) -- the fake just ignores every argument and always returns
    the same one fixture message.
    """

    def __init__(self, *args, **kwargs):
        pass

    def fetch_since(self, folder, since_uid, since_date, limit):
        from app.ingest.email_alerts import RawMailMessage

        raw = (_EMAIL_FIXTURES / "linkedin_single_job.eml").read_bytes()
        return [RawMailMessage(uid=1, raw=raw)]


def _cli_fetch_blocked(url: str):
    from app.ingest.job_url_parser import FetchBlocked

    raise FetchBlocked(f"blocked for CLI test: {url}")


def _set_imap_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("IMAP_USER", "candidate@example.com")
    monkeypatch.setenv("IMAP_PASSWORD", "an-app-specific-password")
    monkeypatch.setattr("app.console.legacy_commands.ImapMailSource", _FakeImapMailSource)
    # `scan_inbox`'s default posting-page fetcher is the real
    # `import_from_url`, which would otherwise make a genuine network
    # request to resolve the fixture's linkedin.com tracking link. This
    # keeps the CLI test hermetic while still exercising the real "fetch
    # blocked -> stub" path a real LinkedIn URL would hit in practice.
    monkeypatch.setattr("app.services.scan_inbox.import_from_url", _cli_fetch_blocked)


def test_scan_with_credentials_reports_a_stub_and_returns_zero(tmp_path, monkeypatch, capsys):
    _set_imap_env(monkeypatch, tmp_path)

    code = main(["scan-inbox"])

    output = capsys.readouterr().out
    assert code == 0
    assert "Scanned 1 alert email" in output
    assert "1 postings found" in output
    assert "1 saved as" in output
    assert "Stubs needing a paste:" in output
    assert "LLM Evaluation Consultant" in output
    assert "—" in output  # no score rendered for a stub


def test_scan_dry_run_reports_but_writes_nothing(tmp_path, monkeypatch, capsys):
    _set_imap_env(monkeypatch, tmp_path)

    code = main(["scan-inbox", "--dry-run"])

    output = capsys.readouterr().out
    assert code == 0
    assert "Dry run: nothing was written." in output

    # A second, non-dry-run scan must still see the message as unprocessed.
    code = main(["scan-inbox"])
    output = capsys.readouterr().out
    assert code == 0
    assert "1 postings found" in output


def test_scan_bad_since_value_reports_a_clean_error(tmp_path, monkeypatch, capsys):
    _set_imap_env(monkeypatch, tmp_path)

    code = main(["scan-inbox", "--since", "not-a-duration"])

    err = capsys.readouterr().err
    assert code == 1
    assert "Traceback" not in err
    assert "--since" in err
