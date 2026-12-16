# BPL Box Cricket Scoring System

A web application for managing a box-cricket league and scoring matches. It is built with FastAPI,
SQLAlchemy 2, Alembic, Jinja2, and HTMX. Match scores and scorecards are derived from immutable ball
events, so the innings can be replayed and the last delivery can be undone.

## Features

- Admin workflows for teams, players, seasons, memberships, and tournament rulesets.
- Match scheduling, round-robin fixture generation, rescheduling, cancellation, and match history.
- Match-start wizard for selecting playing XIs, recording the toss, and choosing opening batters and bowler.
- Ball-by-ball scoring with configurable rules, extras, dismissals, free hits, undo, and scorer locks.
- Public live match list and match center with live score, scorecard, commentary, and match summary.
- Live spectator updates over WebSockets, plus share links and QR codes.
- Printable scorecards and PDF/image scorecard exports.
- Season points tables, batting and bowling leaderboards, and team season statistics.
- CSV/XLSX imports for league and historical records, with a preview before committing.
- Historical match and player statistics.

## Requirements

- Python 3.10 or newer
- Dependencies listed in `requirements.txt`

SQLite is the default database for local development and tests. PostgreSQL with psycopg 3 is
available as an option; standard `postgres://` and `postgresql://` URLs are normalized to the
psycopg 3 SQLAlchemy driver.

## Setup

Create and activate a virtual environment, then install the dependencies:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

For macOS/Linux, activate the environment with `source .venv/bin/activate` and copy the settings
file with `cp .env.example .env`.

Edit `.env` to set the admin PIN and session secret. Development defaults are accepted only when
`ENVIRONMENT=dev`; configure your own `ADMIN_PIN` and `SECRET_KEY` for any other environment.
`SCORER_PIN` is optional and enables a scorer login that cannot access admin pages. See
`.env.example` for database, public URL, rate-limit, and export font settings.

## Database

Apply the migrations included with the project:

```powershell
alembic upgrade head
```

SQLite requires no separate database installation. To use local PostgreSQL instead, create an
empty database, set its URL in `.env`, then apply the migrations:

```dotenv
DATABASE_URL=postgresql://postgres:YOUR_LOCAL_POSTGRES_PASSWORD@localhost:5432/bpl_cricket
```

Create the PostgreSQL database once from PowerShell (with PostgreSQL command-line tools installed):

```powershell
createdb -U postgres bpl_cricket
python -m alembic upgrade head
```

URL-encode special characters in passwords. Keep `.env` private.

The app does not create tables at startup. When changing models, generate and review a new migration
before applying it:

```powershell
alembic revision --autogenerate -m "describe the schema change"
alembic upgrade head
```

## Run and test

Start the development server:

```powershell
uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000>. Log in with the configured admin PIN to manage the league. Public
live pages are available without an admin login.

Run the test suite from the project root:

```powershell
pytest
```

To run the same suite against PostgreSQL, create a **dedicated disposable** database whose name
contains `test` (the test fixture drops and recreates its tables), then run:

```powershell
$env:TEST_DATABASE_URL = "postgresql://postgres:URL_ENCODED_PASSWORD@localhost:5432/bpl_test"
pytest
Remove-Item Env:TEST_DATABASE_URL
```

Leave `TEST_DATABASE_URL` unset to run the tests using isolated SQLite databases.

## Import historical records

Admins can use **Import** in the web menu. Download the matching CSV/XLSX template, upload a file,
review its preview, then confirm to save. Supported imports include teams, players, memberships,
historical match summaries, and player statistics.

The command-line importer previews without saving by default; add `--commit` to save:

```powershell
python scripts/import_file.py teams data/teams.csv
python scripts/import_file.py players data/players.csv --commit
python scripts/import_file.py memberships data/memberships.csv --season "BPL 2026" --commit
```

## Production deployment

Docker Compose runs the app, PostgreSQL, and a daily backup service:

```powershell
Copy-Item .env.example .env
# Set strong SECRET_KEY, ADMIN_PIN, POSTGRES_PASSWORD and optional SCORER_PIN/VIEWER_PIN.
docker compose up --build
```

The app starts on <http://localhost:8000>. Migrations run automatically before Uvicorn starts.

Generate password hashes instead of using plain PINs:

```powershell
python scripts/hash_password.py "a strong password"
```

Put the generated value in `ADMIN_PASSWORD_HASH`, `SCORER_PASSWORD_HASH`, or `VIEWER_PASSWORD_HASH`.

Create a one-off SQLite/PostgreSQL backup:

```powershell
python scripts/backup_db.py --keep 14
```

Daily backups run every 24 hours in Docker through the `backup` service and are retained in
`/app/var/backups` or the local `BACKUP_DIR`.

Restore:

```powershell
python scripts/restore_db.py --sqlite var/backups/bpl-20260101.db
# PostgreSQL custom-format dump:
python scripts/restore_db.py --postgresql var/backups/bpl-20260101.dump
```

Stop the application before restoring, verify the restored database in a disposable environment,
then run `alembic upgrade head` and restart.

### Deployment options

- **VPS:** Use Docker Compose behind Caddy or Nginx for HTTPS.
- **Railway/Render:** Set `DATABASE_URL`, `SECRET_KEY`, `ADMIN_PIN`, `ENVIRONMENT=production`,
  `PUBLIC_BASE_URL`, and `CSRF_ENABLED=true`. Use the Dockerfile and a managed PostgreSQL database.
- **Local ground network:** Run `uvicorn app.main:app --host 0.0.0.0 --port 8000`, set
  `PUBLIC_BASE_URL=http://<laptop-ip>:8000`, and connect phones to the same Wi-Fi.
