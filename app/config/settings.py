from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    anthropic_api_key: str | None = None
    openai_api_key: str | None = None
    llm_provider: str = "anthropic"
    database_url: str = "sqlite:///data/job_huntress.db"
    data_dir: Path = Path("data")
    log_level: str = "INFO"

    @property
    def has_llm(self) -> bool:
        if self.llm_provider == "anthropic":
            return self.anthropic_api_key is not None
        if self.llm_provider == "openai":
            return self.openai_api_key is not None
        return False


@lru_cache
def get_settings() -> Settings:
    return Settings()
