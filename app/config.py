from functools import lru_cache
from pathlib import Path
from typing import Self

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent  # the app/ folder
UPLOAD_DIR = BASE_DIR / "static" / "uploads"

DEFAULT_ADMIN_PIN = "1234"
DEFAULT_SECRET_KEY = "change-this-in-production"


class Settings(BaseSettings):
    """App settings. Values come from environment variables or a .env file."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "BPL Box Cricket Scoring System"
    environment: str = "dev"
    debug: bool = False
    sql_echo: bool = False
    database_url: str = "sqlite:///./bpl_cricket.db"

    admin_pin: str = DEFAULT_ADMIN_PIN
    secret_key: str = DEFAULT_SECRET_KEY

    @model_validator(mode="after")
    def _no_default_secrets_outside_dev(self) -> Self:
        if self.environment.lower() != "dev" and (
            self.admin_pin == DEFAULT_ADMIN_PIN or self.secret_key == DEFAULT_SECRET_KEY
        ):
            raise ValueError("Set your own ADMIN_PIN and SECRET_KEY when ENVIRONMENT is not 'dev'.")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()