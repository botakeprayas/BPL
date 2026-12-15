from functools import lru_cache
from pathlib import Path
from typing import Self

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent  # the app/ folder
UPLOAD_DIR = BASE_DIR / "static" / "uploads"

DEFAULT_ADMIN_PIN = "1234"
DEFAULT_SECRET_KEY = "change-this-in-production"


def normalize_database_url(url: str) -> str:
    """Use the psycopg 3 SQLAlchemy dialect for PostgreSQL URLs."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


class Settings(BaseSettings):
    """App settings. Values come from environment variables or a .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    app_name: str = "BPL Box Cricket Scoring System"
    environment: str = "dev"
    debug: bool = False
    sql_echo: bool = False
    database_url: str = "sqlite:///./bpl_cricket.db"

    admin_pin: str = DEFAULT_ADMIN_PIN
    secret_key: str = DEFAULT_SECRET_KEY
    scorer_pin: str = ""  # PIN for the scorer role (can score, cannot use the admin pages). Empty = no scorer login
    viewer_pin: str = ""  # optional PIN for the viewer role
    admin_password_hash: str = ""
    scorer_password_hash: str = ""
    viewer_password_hash: str = ""
    csrf_enabled: bool | None = None
    log_level: str = "INFO"
    backup_dir: str = "var/backups"
    scorer_lock_seconds: int = 120  # a scorer who is idle this long loses the match lock
    public_base_url: str = ""  # e.g. http://192.168.1.20:8000 or https://bpl.example.com: used for share links + QR codes
    public_rate_limit_per_minute: int = 300  # requests per IP per minute on the public pages (a ground's wifi shares one IP)
    ws_max_per_ip: int = 20  # live WebSocket connections allowed per IP
    trust_proxy_headers: bool = False  # True behind a reverse proxy: use X-Forwarded-For as the visitor's IP

    export_rate_limit_per_minute: int = 20  # PDF / image downloads per IP per minute (they cost more than a page)
    pdf_font_path: str = ""  # optional .ttf for names that need more than English letters (see scorecard_export.py)
    pdf_font_bold_path: str = ""
    image_font_path: str = ""
    image_font_bold_path: str = ""

    import_dir: str = "var/imports"  # temp copies of uploaded import files (deleted after 24h)

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_database_url(cls, value: str) -> str:
        return normalize_database_url(value)

    @model_validator(mode="after")
    def _no_default_secrets_outside_dev(self) -> Self:
        if self.csrf_enabled is None:
            self.csrf_enabled = self.environment.lower() != "dev"
        if self.environment.lower() != "dev" and (
            self.admin_pin == DEFAULT_ADMIN_PIN or self.secret_key == DEFAULT_SECRET_KEY
        ):
            raise ValueError("Set your own ADMIN_PIN and SECRET_KEY when ENVIRONMENT is not 'dev'.")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()