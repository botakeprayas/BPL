from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy.orm import Session

from app import services
from app.db import get_db
from app.deps import flash, redirect, require_admin
from app.models import Team
from app.services import ValidationError
from app.templating import templates
from app.uploads import save_image

router = APIRouter(prefix="/teams", dependencies=[Depends(require_admin)])


def _form(request, action, title, values, error=None, status=200):
    return templates.TemplateResponse(
        request, "team_form.html", {"action": action, "title": title, "v": values, "error": error},
        status_code=status,
    )


@router.get("")
def index(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(request, "teams.html", {"teams": services.list_teams(db)})


@router.get("/new")
def new_form(request: Request):
    return _form(request, "/teams/new", "Add team", {"name": "", "short_name": "", "color": services.DEFAULT_COLOR})


@router.post("/new")
async def create(request: Request, name: str = Form(""), short_name: str = Form(""), color: str = Form(""),
                 logo: UploadFile | None = File(None), db: Session = Depends(get_db)):
    values = {"name": name, "short_name": short_name, "color": color or services.DEFAULT_COLOR}
    try:
        logo_path = await save_image(logo)
        team = services.create_team(db, name, short_name, color, logo_path)
    except ValidationError as e:
        return _form(request, "/teams/new", "Add team", values, str(e), 400)
    flash(request, f'Team "{team.name}" added.')
    return redirect("/teams")


@router.get("/{team_id}/edit")
def edit_form(team_id: int, request: Request, db: Session = Depends(get_db)):
    t = db.get(Team, team_id)
    if not t:
        flash(request, "Team not found.", "err")
        return redirect("/teams")
    return _form(request, f"/teams/{t.id}/edit", f"Edit {t.name}",
                 {"name": t.name, "short_name": t.short_name, "color": t.color or services.DEFAULT_COLOR,
                  "logo_path": t.logo_path})


@router.post("/{team_id}/edit")
async def edit(team_id: int, request: Request, name: str = Form(""), short_name: str = Form(""),
               color: str = Form(""), logo: UploadFile | None = File(None), db: Session = Depends(get_db)):
    values = {"name": name, "short_name": short_name, "color": color or services.DEFAULT_COLOR}
    try:
        logo_path = await save_image(logo)
        services.update_team(db, team_id, name, short_name, color, logo_path)
    except ValidationError as e:
        return _form(request, f"/teams/{team_id}/edit", "Edit team", values, str(e), 400)
    flash(request, "Team updated.")
    return redirect("/teams")


@router.post("/{team_id}/toggle")
def toggle(team_id: int, request: Request, db: Session = Depends(get_db)):
    t = db.get(Team, team_id)
    if not t:
        flash(request, "Team not found.", "err")
    else:
        services.set_team_active(db, team_id, not t.is_active)
        flash(request, f'Team "{t.name}" {"activated" if t.is_active else "deactivated"}.')
    return redirect("/teams")