"""Create SQLite or PostgreSQL backups once or every 24 hours."""
from __future__ import annotations

import argparse
import sqlite3
import subprocess
import time
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings


def backup_once(backup_dir: Path) -> Path:
    settings = get_settings()
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    url = make_url(settings.database_url)

    if url.get_backend_name() == "sqlite":
        source_path = Path(url.database)
        if not source_path.is_absolute():
            source_path = Path.cwd() / source_path
        target = backup_dir / f"bpl-{stamp}.db"
        with sqlite3.connect(str(source_path)) as source:
            with sqlite3.connect(str(target)) as destination:
                source.backup(destination)
        return target

    if url.get_backend_name().startswith("postgres"):
        target = backup_dir / f"bpl-{stamp}.dump"
        dsn = settings.database_url.replace("postgresql+psycopg://", "postgresql://")
        with target.open("wb") as output:
            subprocess.run(
                ["pg_dump", "--format=custom", dsn],
                stdout=output,
                check=True,
            )
        return target
    raise RuntimeError("Backup supports SQLite and PostgreSQL database URLs.")


def prune(backup_dir: Path, keep: int) -> None:
    files = sorted(
        (p for p in backup_dir.iterdir() if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in files[keep:]:
        old.unlink()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--daily", action="store_true", help="Run indefinitely and create a backup every 24 hours.")
    parser.add_argument("--interval-hours", type=float, default=24.0)
    parser.add_argument("--keep", type=int, default=14)
    args = parser.parse_args()

    backup_dir = Path(get_settings().backup_dir)
    if not args.daily:
        target = backup_once(backup_dir)
        prune(backup_dir, args.keep)
        print(target)
        return

    while True:
        target = backup_once(backup_dir)
        prune(backup_dir, args.keep)
        print(f"Created {target}", flush=True)
        time.sleep(max(60, args.interval_hours * 3600))


if __name__ == "__main__":
    main()
