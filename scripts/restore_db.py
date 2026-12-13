"""Restore a SQLite database or PostgreSQL backup."""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sqlite", type=Path)
    parser.add_argument("--postgresql", type=Path)
    args = parser.parse_args()
    if bool(args.sqlite) == bool(args.postgresql):
        parser.error("Choose exactly one of --sqlite or --postgresql.")

    settings = get_settings()
    url = make_url(settings.database_url)

    if args.sqlite:
        if url.get_backend_name() != "sqlite":
            parser.error("This DATABASE_URL is not SQLite.")
        if not args.sqlite.exists():
            parser.error("SQLite backup file not found.")
        target = Path(url.database)
        if not target.is_absolute():
            target = Path.cwd() / target
        if target.exists():
            rollback = target.with_suffix(target.suffix + ".pre-restore")
            shutil.copy2(target, rollback)
            print(f"Existing database saved as {rollback}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(args.sqlite)) as source:
            with sqlite3.connect(str(target)) as destination:
                source.backup(destination)
        print(f"Restored SQLite database to {target}")
        return

    if url.get_backend_name() not in ("postgres", "postgresql"):
        parser.error("This DATABASE_URL is not PostgreSQL.")
    if not args.postgresql.exists():
        parser.error("PostgreSQL backup file not found.")
    dsn = settings.database_url.replace("postgresql+psycopg://", "postgresql://")
    subprocess.run(
        ["pg_restore", "--clean", "--if-exists", "--dbname", dsn, str(args.postgresql)],
        check=True,
    )
    print("Restored PostgreSQL database.")


if __name__ == "__main__":
    main()
