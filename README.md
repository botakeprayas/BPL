# BPL Box Cricket Scoring System

FastAPI + SQLAlchemy 2 + Alembic + Jinja2/HTMX/Tailwind. Every delivery is stored as an immutable
ball event; scorecards and stats are derived from balls.

## Setup
```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
```

## Database
```bash
alembic revision --autogenerate -m "initial schema"   # only once; commit the generated file
alembic upgrade head
```

## Run / test
```bash
uvicorn app.main:app --reload    # http://127.0.0.1:8000  and  /health
pytest
```
