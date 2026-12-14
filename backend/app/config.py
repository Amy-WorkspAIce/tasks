"""Runtime configuration, read from environment variables prefixed with ``AMY_``."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AMY_", env_file=".env", extra="ignore")

    # Where tasks and notes live (SQLite) and secrets. Map to a volume.
    data_dir: Path = Path("/data")

    # Tasks' own API key: for its web UI, its API and its MCP endpoint. Auto-generated into
    # data_dir if unset (the hub sets it).
    api_key: str | None = None

    # Signs the hub's sign-in tokens (the hub generates it): people open Tasks from the hub
    # with their own account. Without it the app has a single user (whoever has the key).
    hub_secret: str | None = None

    # The AI Platform, for AI features inside the app (optional). The hub passes these in.
    ai_url: str | None = None
    ai_key: str | None = None

    # Docs, Sheets and Slides (the hub passes these in), for linked documents' real titles.
    docs_url: str | None = None
    docs_key: str | None = None
    sheets_url: str | None = None
    sheets_key: str | None = None
    slides_url: str | None = None
    slides_key: str | None = None

    # GitHub token for GitHub links on tasks; usually set in Settings instead (this wins).
    github_token: str | None = None

    # Largest file that can be attached to a task, in MB.
    max_upload_mb: int = 25

    # Deleted tasks and notes stay in the trash this long.
    trash_days: int = 30

    # Directory holding the built frontend. Served at / when present.
    static_dir: Path = Path("/app/static")


@lru_cache
def get_settings() -> Settings:
    return Settings()
