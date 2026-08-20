from typer.testing import CliRunner

from app.cli import app, main


def configure_test_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/console.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    for name in ("IMAP_HOST", "IMAP_PORT", "IMAP_USER", "IMAP_PASSWORD", "IMAP_FOLDER"):
        monkeypatch.delenv(name, raising=False)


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
