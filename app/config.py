from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    TMS_SANDBOX_BASE_URL: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-helium"
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/dellivery"
    PORT: int = 8000
    EVAL_HOOKS_ENABLED: bool = False
    REMINDER_DELAY_SECONDS: int = 4 * 60 * 60
    REMINDER_SCAN_INTERVAL_SECONDS: int = 60
    TMS_RATE_LIMIT_PER_MINUTE: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()
