from pathlib import Path

from sqlalchemy.engine import make_url

from app.config.paths import REPO_ROOT
from app.config.settings import Settings


def test_settings_load_without_any_api_key():
    s = Settings(_env_file=None)
    assert s.anthropic_api_key is None
    assert s.has_llm is False
    assert s.llm_provider == "gemini"


def test_settings_reports_llm_available_when_key_present():
    s = Settings(_env_file=None, llm_provider="anthropic", anthropic_api_key="sk-test")
    assert s.has_llm is True


def test_settings_reports_gemini_available_when_selected_key_present():
    s = Settings(
        _env_file=None,
        llm_provider="gemini",
        gemini_api_key="test-key",
        gemini_model="gemini-3.8-flash",
    )
    assert s.has_llm is True
    assert s.gemini_model == "gemini-3.8-flash"


def test_settings_repr_redacts_api_keys_and_imap_password():
    s = Settings(
        _env_file=None,
        anthropic_api_key="anthropic-secret",
        openai_api_key="openai-secret",
        gemini_api_key="gemini-secret",
        imap_password="imap-secret",
    )

    rendered = repr(s)
    for secret in ("anthropic-secret", "openai-secret", "gemini-secret", "imap-secret"):
        assert secret not in rendered


def test_blank_selected_api_key_is_not_available():
    s = Settings(_env_file=None, llm_provider="gemini", gemini_api_key="")
    assert s.has_llm is False


# --- Bug 1: relative DATA_DIR/DATABASE_URL must not resolve against cwd ---
#
# Before the fix, `data_dir: Path = Path("data")` and
# `database_url: str = "sqlite:///data/job_huntress.db"` were stored
# verbatim. Nothing in `Settings` itself is cwd-sensitive, so a bare
# equality check between two `Settings()` built from different working
# directories would pass even on the buggy code (the same literal relative
# string comes back both times) -- the bug only bites later, when
# SQLAlchemy resolves that relative sqlite path against whatever the
# process's cwd is *at connection time*. These tests instead assert the
# resolved value is absolute and anchored under `REPO_ROOT`, which the old,
# unpatched code fails: its `data_dir` stays the relative `Path("data")`
# and its `database_url`'s path stays the relative `"data/job_huntress.db"`.


def test_relative_data_dir_is_anchored_to_repo_root(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    s = Settings(_env_file=None)
    assert s.data_dir.is_absolute()
    assert s.data_dir == REPO_ROOT / "data"


def test_relative_database_url_is_anchored_to_repo_root(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    s = Settings(_env_file=None)
    database_path = Path(make_url(s.database_url).database)
    assert database_path.is_absolute()
    assert database_path == REPO_ROOT / "data" / "job_huntress.db"


def test_relative_paths_resolve_identically_from_any_working_directory(monkeypatch, tmp_path):
    """The actual regression: two `Settings()` built with the untouched
    defaults, from two different working directories, must agree on
    exactly the same database file and data directory."""
    first_cwd = tmp_path / "repo-root-like"
    second_cwd = tmp_path / "somewhere" / "else" / "entirely"
    first_cwd.mkdir()
    second_cwd.mkdir(parents=True)

    monkeypatch.chdir(first_cwd)
    from_first = Settings(_env_file=None)

    monkeypatch.chdir(second_cwd)
    from_second = Settings(_env_file=None)

    assert from_first.database_url == from_second.database_url
    assert from_first.data_dir == from_second.data_dir


def test_absolute_data_dir_override_is_left_untouched(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    override = tmp_path / "custom-data"
    s = Settings(_env_file=None, data_dir=override)
    assert s.data_dir == override


def test_absolute_database_url_override_is_left_untouched(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    override = f"sqlite:///{tmp_path}/custom.db"
    s = Settings(_env_file=None, database_url=override)
    assert s.database_url == override


def test_non_sqlite_database_url_passes_through_unchanged(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    override = "postgresql://user:pass@host/db"
    s = Settings(_env_file=None, database_url=override)
    assert s.database_url == override


def test_in_memory_sqlite_url_passes_through_unchanged(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for override in ("sqlite:///:memory:", "sqlite://"):
        s = Settings(_env_file=None, database_url=override)
        assert s.database_url == override
