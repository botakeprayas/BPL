import pytest
from sqlalchemy.orm import Session

from app.db import make_engine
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
