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

## Importing old records (Admin login -> Import)
Web: **Import** in the menu. Check a file first (nothing is saved), then press Confirm.
Order: Teams, Players, Memberships, Match summaries, Player stats. Templates can be downloaded on that page.

Command line (dry run unless `--commit`):
```bash
python scripts/import_file.py teams data/teams.csv
python scripts/import_file.py players data/players.csv --commit
python scripts/import_file.py memberships data/players.csv --season "BPL 2026" --commit
```
After pulling this phase run: `alembic revision --autogenerate -m "phase 3 history and import tables"` then `alembic upgrade head`.