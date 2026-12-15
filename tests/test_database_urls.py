import pytest
from sqlalchemy.engine import make_url

from app.config import Settings, normalize_database_url
from app.db import make_engine


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgres://user:pass@localhost/bpl", "postgresql+psycopg://user:pass@localhost/bpl"),
        ("postgresql://user:pass@localhost/bpl", "postgresql+psycopg://user:pass@localhost/bpl"),
        ("postgresql+psycopg://user:pass@localhost/bpl", "postgresql+psycopg://user:pass@localhost/bpl"),
        ("sqlite:///./bpl.db", "sqlite:///./bpl.db"),
    ],
)
def test_database_url_normalization(url, expected):
    assert normalize_database_url(url) == expected


def test_settings_normalize_render_postgres_url():
    settings = Settings(
        _env_file=None,
        database_url="postgres://user:pass@localhost/bpl",
    )
    assert settings.database_url == "postgresql+psycopg://user:pass@localhost/bpl"


def test_engine_normalizes_postgres_url_and_enables_pre_ping():
    engine = make_engine("postgresql://user:pass@localhost/bpl")
    try:
        assert engine.url.drivername == "postgresql+psycopg"
        assert engine.pool._pre_ping is True
    finally:
        engine.dispose()


def test_engine_keeps_sqlite_connection_options_and_foreign_keys(tmp_path):
    engine = make_engine(f"sqlite:///{(tmp_path / 'foreign-keys.db').as_posix()}")
    try:
        with engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert make_url(str(engine.url)).get_backend_name() == "sqlite"
        assert engine.pool._pre_ping is False
    finally:
        engine.dispose()
