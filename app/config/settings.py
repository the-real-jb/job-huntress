from functools import lru_cache
from pathlib import Path
from typing import Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

from app.config.paths import REPO_ROOT


def _anchor_sqlite_url(url: str, repo_root: Path) -> str:
    """Anchor a relative `sqlite:///<path>` URL's path to `repo_root`.

    Without this, `sqlite:///data/job_huntress.db` resolves against the
    process's *current working directory* -- so `jh list` run from the repo
    root, from `/tmp`, and from `$HOME` each open a different, silently
    empty database. An absolute path (`sqlite:////abs/path.db`) is left
    completely untouched, since that is exactly how a user overrides the
    default. Non-sqlite URLs, and sqlite's various in-memory spellings
    (`:memory:`, `""`, `file::memory:...`, `?mode=memory`), pass through
    unchanged -- there is no on-disk path to anchor.
    """
    try:
        parsed = make_url(url)
    except Exception:
        # Let the invalid URL surface later, at engine-creation time, with
        # a real SQLAlchemy error -- not here, disguised as a path bug.
        return url
    if parsed.get_backend_name() != "sqlite":
        return url
    database = parsed.database
    if database is None or database in {"", ":memory:"}:
        return url
    if database.startswith("file::memory:") or parsed.query.get("mode") == "memory":
        return url
    path = Path(database)
    if path.is_absolute():
        return url
    return str(parsed.set(database=str(repo_root / path)))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.8-flash"
    llm_provider: str = "anthropic"
    database_url: str = "sqlite:///data/job_huntress.db"
    data_dir: Path = Path("data")
    log_level: str = "INFO"

    # IMAP for `scan` (job-alert email ingestion). All optional -- the core
    # loop (ingest/score/packet/list/...) never touches these. `imap_password`
    # is a secret: never log it, never print it, never put it in an audit
    # payload. See `app.security.pii_redaction`/`app.security.secret_fields`.
    imap_host: str | None = None
    imap_port: int = 993
    imap_user: str | None = None
    imap_password: SecretStr | None = None
    imap_folder: str = "INBOX"
    imap_use_ssl: bool = True

    @model_validator(mode="after")
    def _anchor_relative_paths_to_repo_root(self) -> Self:
        """Resolve a relative `data_dir`/`database_url` against the repo root.

        Anchored once, here, at the settings boundary, so every downstream
        consumer (`app.tracker.db`, `app.cli`, ...) sees an
        already-resolved value instead of re-deriving one against whatever
        the process's current working directory happens to be. An absolute
        override of either setting is left completely untouched -- that is
        the documented way to point the tool at a different location.
        """
        if not self.data_dir.is_absolute():
            self.data_dir = REPO_ROOT / self.data_dir
        self.database_url = _anchor_sqlite_url(self.database_url, REPO_ROOT)
        return self

    @property
    def has_llm(self) -> bool:
        if self.llm_provider == "anthropic":
            return self.anthropic_api_key is not None and bool(
                self.anthropic_api_key.get_secret_value()
            )
        if self.llm_provider == "openai":
            return self.openai_api_key is not None and bool(self.openai_api_key.get_secret_value())
        if self.llm_provider == "gemini":
            return self.gemini_api_key is not None and bool(self.gemini_api_key.get_secret_value())
        return False

    @property
    def has_imap(self) -> bool:
        """Whether enough IMAP settings are present for `scan` to run at all.

        `imap_port`/`imap_folder`/`imap_use_ssl` all have usable defaults,
        so only host/user/password -- the three values with no sane
        default -- gate this.
        """
        return (
            self.imap_host is not None
            and self.imap_user is not None
            and self.imap_password is not None
            and bool(self.imap_password.get_secret_value())
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
