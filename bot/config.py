from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Centralized configuration.

    Important:
    - Secrets must come from environment variables (or .env for local dev).
    - Do not hardcode tokens/credentials.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    bot_token: str = Field(..., alias="BOT_TOKEN")

    redis_url: str = Field("redis://localhost:6379/0", alias="REDIS_URL")
    database_url: str = Field("sqlite+aiosqlite:///./bot.db", alias="DATABASE_URL")

    # GigaChat Lite credentials are used ONLY for intent recognition and explain.
    gigachat_client_id: str | None = Field(None, alias="GIGACHAT_CLIENT_ID")
    gigachat_client_secret: str | None = Field(None, alias="GIGACHAT_CLIENT_SECRET")
    gigachat_scope: str | None = Field(None, alias="GIGACHAT_SCOPE")
    gigachat_base_url: str | None = Field(None, alias="GIGACHAT_BASE_URL")

    log_level: str = Field("INFO", alias="LOG_LEVEL")


def load_settings() -> Settings:
    return Settings()

