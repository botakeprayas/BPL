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
`.env` has `ADMIN_PIN` and `SECRET_KEY`. The defaults only work while `ENVIRONMENT=dev`.

## Database (tables are created ONLY by Alembic, never by the app)
```bash
alembic revision --autogenerate -m "initial schema"   # only once; commit the generated file
alembic upgrade head
```

## Run / test
```bash
uvicorn app.main:app --reload    # http://127.0.0.1:8000   (Admin login -> Players / Teams / Seasons)
pytest
```
