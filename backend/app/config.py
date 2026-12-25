"""Runtime configuration, read from environment variables prefixed with ``AMY_``."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AMY_", env_file=".env", extra="ignore")

    data_dir: Path = Path("/data")

    api_key: str | None = None

    hub_secret: str | None = None

    ai_url: str | None = None
    ai_key: str | None = None

    docs_url: str | None = None
    docs_key: str | None = None
    calendar_url: str | None = None
    calendar_key: str | None = None
    directory_url: str | None = None
    directory_key: str | None = None
    sheets_url: str | None = None
    sheets_key: str | None = None
    slides_url: str | None = None
    slides_key: str | None = None

    github_token: str | None = None

    max_upload_mb: int = 25

    trash_days: int = 30

    calendar_allow_hosts: str = ""

    static_dir: Path = Path("/app/static")


@lru_cache
def get_settings() -> Settings:
    return Settings()
