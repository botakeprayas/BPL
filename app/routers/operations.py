import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import require_admin
from app.services import export_service
from app.templating import templates

router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])


@router.get("/operations")
def operations(request: Request):
    return templates.TemplateResponse(request, "operations.html", {
        "page_title": "Admin operations",
        "backup_dir": get_settings().backup_dir,
    })


@router.get("/exports/{kind}")
def export_data(kind: str, format: str = "xlsx", db: Session = Depends(get_db)):
    if kind not in ("players", "matches", "balls"):
        raise HTTPException(status_code=404, detail="Unknown export type.")
    if format not in ("csv", "xlsx"):
        raise HTTPException(status_code=400, detail="Format must be csv or xlsx.")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if format == "csv":
        content = export_service.export_csv(db, kind)
        media = "text/csv"
        filename = f"bpl-{kind}-{stamp}.csv"
    else:
        content = export_service.export_xlsx(db, kind)
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = f"bpl-{kind}-{stamp}.xlsx"
    return Response(content, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'
    })


@router.get("/backup/download")
def download_backup():
    settings = get_settings()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    url = make_url(settings.database_url)
    if url.get_backend_name() == "sqlite":
        database = url.database
        if not database:
            raise HTTPException(status_code=500, detail="SQLite database path is not configured.")
        path = Path(database)
        if not path.is_absolute():
            path = Path.cwd() / path
        if not path.exists():
            raise HTTPException(status_code=404, detail="Database file not found.")
        with sqlite3.connect(str(path)) as source:
            with sqlite3.connect(":memory:") as target:
                source.backup(target)
                if hasattr(target, "serialize"):
                    content = target.serialize()
                else:
                    content = "".join(
                        line + "\n" for line in target.iterdump()
                    ).encode("utf-8")
        filename = f"bpl-backup-{stamp}.db"
        media = "application/vnd.sqlite3"
    elif url.get_backend_name().startswith("postgres"):
        try:
            dsn = settings.database_url.replace("postgresql+psycopg://", "postgresql://")
            content = subprocess.check_output(["pg_dump", "--format=custom", dsn])
        except (FileNotFoundError, subprocess.CalledProcessError) as exc:
            raise HTTPException(status_code=501, detail="PostgreSQL pg_dump is unavailable.") from exc
        filename = f"bpl-backup-{stamp}.dump"
        media = "application/octet-stream"
    else:
        raise HTTPException(status_code=501, detail="Database backups are supported for SQLite and PostgreSQL.")
    return Response(content, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'
    })
