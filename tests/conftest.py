import os
import sqlite3
import tempfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

# Keep app-level utilities (such as the admin backup route) isolated from the
# developer's configured database. PostgreSQL fixture testing uses TEST_DATABASE_URL.
_test_support_dir = tempfile.TemporaryDirectory(prefix="bpl-tests-")
_test_support_db = os.path.join(_test_support_dir.name, "support.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_test_support_db.replace(os.sep, '/')}"
with sqlite3.connect(_test_support_db):
    pass

from app.config import normalize_database_url  # noqa: E402
from app.db import get_db, make_engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402


@pytest.fixture()
def engine(tmp_path):
    """Fresh SQLite DB per test or a dedicated TEST_DATABASE_URL PostgreSQL DB."""
    test_database_url = os.getenv("TEST_DATABASE_URL")
    health_module = None
    original_health_engine = None
    if test_database_url:
        test_database_url = normalize_database_url(test_database_url)
        parsed_url = make_url(test_database_url)
        if parsed_url.get_backend_name() not in ("postgres", "postgresql"):
            raise RuntimeError("TEST_DATABASE_URL must point to a dedicated PostgreSQL test database.")
        if not parsed_url.database or "test" not in parsed_url.database.lower():
            raise RuntimeError("The TEST_DATABASE_URL database name must contain 'test'; tests recreate its tables.")
        eng = make_engine(test_database_url)
        Base.metadata.drop_all(eng)
        from app.routers import health

        health_module = health
        original_health_engine = health.engine
        health.engine = eng
    else:
        eng = make_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()
    if health_module is not None:
        health_module.engine = original_health_engine


@pytest.fixture()
def session(engine):
    with Session(engine) as s:
        yield s


@pytest.fixture()
def client(session):
    """Web client whose requests use the test session (so tests can inspect the DB afterwards)."""
    app.dependency_overrides[get_db] = lambda: session
    yield TestClient(app, follow_redirects=False)
    app.dependency_overrides.clear()


def pytest_sessionfinish(session, exitstatus):
    from app.db import engine as app_engine

    app_engine.dispose()
    _test_support_dir.cleanup()