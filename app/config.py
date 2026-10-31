from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """App settings. Values come from environment variables or a .env file."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "BPL Box Cricket Scoring System"
    environment: str = "dev"
    debug: bool = False
    sql_echo: bool = False
    database_url: str = "sqlite:///./bpl_cricket.db"


@lru_cache
def get_settings() -> Settings:
    return Settings()
