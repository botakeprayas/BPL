import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db import get_db, make_engine
from app.main import app
from app.models import Base


@pytest.fixture()
def engine(tmp_path):
    """Fresh SQLite file DB per test, schema built from the models, foreign keys ON."""
    eng = make_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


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