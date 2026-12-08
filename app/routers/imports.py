import json
import re
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import flash, redirect, require_admin
from app.services import importing
from app.services.importing.readers import MAX_BYTES
from app.templating import templates

router = APIRouter(prefix="/import", dependencies=[Depends(require_admin)])

_TOKEN = re.compile(r"^[0-9a-f]{32}$")
_KEEP_SECONDS = 24 * 3600


def _dir() -> Path:
    d = Path(get_settings().import_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _purge_old(d: Path) -> None:
    now = time.time()
    for f in d.iterdir():
        if f.is_file() and now - f.stat().st_mtime > _KEEP_SECONDS:
            f.unlink(missing_ok=True)


def _load(token: str):
    """Returns (meta dict, file bytes) or None if the token is invalid or expired."""
    if not _TOKEN.fullmatch(token or ""):
        return None
    d = _dir()
    meta_p, data_p = d / f"{token}.json", d / f"{token}.data"
    if not (meta_p.exists() and data_p.exists()):
        return None
    return json.loads(meta_p.read_text()), data_p.read_bytes()


@router.get("")
def home(request: Request):
    return templates.TemplateResponse(request, "import_home.html", {"kinds": importing.KINDS, "page_title": "Import"})


@router.get("/templates/{filename}")
def download_template(filename: str):
    kind, _, fmt = filename.rpartition(".")
    if kind not in importing.KINDS or fmt not in ("csv", "xlsx"):
        return Response("Unknown template.", status_code=404)
    if fmt == "csv":
        content, mime = importing.template_csv(kind), "text/csv"
    else:
        content = importing.template_xlsx(kind)
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(content, media_type=mime,
                    headers={"Content-Disposition": f'attachment; filename="bpl_import_{kind}.{fmt}"'})


@router.post("/preview")
async def preview(request: Request, kind: str = Form(""), default_season: str = Form(""),
                  file: UploadFile | None = File(None), db: Session = Depends(get_db)):
    if kind not in importing.KINDS:
        flash(request, "Choose what you are importing.", "err")
        return redirect("/import")
    if not file or not file.filename:
        flash(request, "Choose a file to upload.", "err")
        return redirect("/import")
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        flash(request, "File is larger than 5 MB. Split it into parts.", "err")
        return redirect("/import")

    d = _dir()
    _purge_old(d)
    token = uuid.uuid4().hex
    (d / f"{token}.data").write_bytes(data)
    (d / f"{token}.json").write_text(json.dumps(
        {"filename": file.filename, "kind": kind, "default_season": default_season.strip()}))

    plan = importing.build_plan(db, kind, file.filename, data, default_season, user="admin")
    return templates.TemplateResponse(request, "import_preview.html", {
        "plan": plan, "spec": importing.KINDS[kind], "token": token, "page_title": "Import preview",
        "shown": plan.results[:500], "counts": plan.counts,
    })


@router.post("/commit")
def commit(request: Request, token: str = Form(""), db: Session = Depends(get_db)):
    loaded = _load(token)
    if loaded is None:
        flash(request, "This upload has expired or was already imported. Please upload the file again.", "err")
        return redirect("/import")
    meta, data = loaded
    try:
        plan = importing.commit_plan(db, meta["kind"], meta["filename"], data, meta["default_season"], user="admin")
    except importing.ImportFailed as e:
        flash(request, str(e), "err")
        return redirect("/import")
    d = _dir()
    (d / f"{token}.report.csv").write_bytes(importing.report_csv(plan))
    (d / f"{token}.data").unlink(missing_ok=True)  # one confirm per upload
    return templates.TemplateResponse(request, "import_result.html", {
        "plan": plan, "spec": importing.KINDS[meta["kind"]], "token": token, "counts": plan.counts,
        "problems": [r for r in plan.results if r.status in ("error", "warning")][:500],
        "page_title": "Import result",
    })


@router.get("/report/{name}")
def report(name: str, db: Session = Depends(get_db)):
    token = name.removesuffix(".csv")
    if not _TOKEN.fullmatch(token):
        return Response("Not found.", status_code=404)
    d = _dir()
    saved = d / f"{token}.report.csv"
    if saved.exists():
        content = saved.read_bytes()
    else:
        loaded = _load(token)
        if loaded is None:
            return Response("Report expired.", status_code=404)
        meta, data = loaded
        content = importing.report_csv(
            importing.build_plan(db, meta["kind"], meta["filename"], data, meta["default_season"]))
    return Response(content, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="import_problems_{token[:8]}.csv"'})