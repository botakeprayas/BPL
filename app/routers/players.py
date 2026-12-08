from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy.orm import Session

from app import services
from app.db import get_db
from app.deps import flash, parse_date, redirect, require_admin
from app.models import Player
from app.services import DuplicateWarning, ValidationError
from app.templating import templates
from app.uploads import save_image
from app.services import career_stats

router = APIRouter(prefix="/players", dependencies=[Depends(require_admin)])

_CONST = {
    "roles": services.ROLE_LABELS,
    "bat_styles": services.BATTING_LABELS,
    "bowl_styles": services.BOWLING_LABELS,
}


def _form(request, action, title, values, error=None, duplicates=None, status=200):
    return templates.TemplateResponse(request, "player_form.html", {
        "action": action, "title": title, "v": values, "error": error, "duplicates": duplicates, **_CONST,
    }, status_code=status)


def _values(p: Player):
    return {"first_name": p.first_name, "last_name": p.last_name or "",
            "date_of_birth": p.date_of_birth.isoformat() if p.date_of_birth else "",
            "age": p.age_note or "", "phone": p.phone or "", "batting_style": p.batting_style or "",
            "bowling_style": p.bowling_style or "", "role": p.role or "", "photo_path": p.photo_path}


def _data(v: dict) -> dict:
    return {"first_name": v["first_name"], "last_name": v["last_name"],
            "date_of_birth": parse_date(v["date_of_birth"]), "age_note": v["age"], "phone": v["phone"],
            "batting_style": v["batting_style"], "bowling_style": v["bowling_style"], "role": v["role"]}


@router.get("")
def index(request: Request, q: str = "", role: str = "", status: str = "active", team_id: str = "",
          db: Session = Depends(get_db)):
    tid = int(team_id) if team_id.isdigit() else None
    players = services.list_players(db, q=q or None, role=role or None, status=status, team_id=tid)
    return templates.TemplateResponse(request, "players.html", {
        "players": players, "teams": services.list_teams(db),
        "current": services.current_teams(db, [p.id for p in players]),
        "f": {"q": q, "role": role, "status": status, "team_id": tid}, **_CONST,
    })


@router.get("/new")
def new_form(request: Request):
    blank = {k: "" for k in ("first_name", "last_name", "date_of_birth", "age", "phone",
                             "batting_style", "bowling_style", "role")}
    return _form(request, "/players/new", "Add player", blank)


@router.post("/new")
async def create(request: Request, first_name: str = Form(""), last_name: str = Form(""),
                 date_of_birth: str = Form(""), age: str = Form(""), phone: str = Form(""),
                 batting_style: str = Form(""), bowling_style: str = Form(""), role: str = Form(""),
                 confirm_duplicate: str = Form(""), photo: UploadFile | None = File(None),
                 db: Session = Depends(get_db)):
    v = dict(first_name=first_name, last_name=last_name, date_of_birth=date_of_birth, age=age, phone=phone,
             batting_style=batting_style, bowling_style=bowling_style, role=role)
    try:
        photo_path = await save_image(photo)
        p = services.create_player(db, _data(v), photo_path, force=bool(confirm_duplicate))
    except DuplicateWarning as e:
        return _form(request, "/players/new", "Add player", v, str(e), e.matches, 409)
    except ValidationError as e:
        return _form(request, "/players/new", "Add player", v, str(e), None, 400)
    flash(request, f"Player {p.full_name} added.")
    return redirect(f"/players/{p.id}")


@router.get("/{player_id}")
def profile(player_id: int, request: Request, db: Session = Depends(get_db)):
    p = db.get(Player, player_id)
    if not p:
        flash(request, "Player not found.", "err")
        return redirect("/players")
    seasons, totals = career_stats.career_summary(db, player_id)
    return templates.TemplateResponse(request, "player_profile.html", {
        "p": p, "history": services.player_history(db, player_id), "career": seasons, "career_total": totals})


@router.get("/{player_id}/edit")
def edit_form(player_id: int, request: Request, db: Session = Depends(get_db)):
    p = db.get(Player, player_id)
    if not p:
        flash(request, "Player not found.", "err")
        return redirect("/players")
    return _form(request, f"/players/{p.id}/edit", f"Edit {p.full_name}", _values(p))


@router.post("/{player_id}/edit")
async def edit(player_id: int, request: Request, first_name: str = Form(""), last_name: str = Form(""),
               date_of_birth: str = Form(""), age: str = Form(""), phone: str = Form(""),
               batting_style: str = Form(""), bowling_style: str = Form(""), role: str = Form(""),
               confirm_duplicate: str = Form(""), photo: UploadFile | None = File(None),
               db: Session = Depends(get_db)):
    v = dict(first_name=first_name, last_name=last_name, date_of_birth=date_of_birth, age=age, phone=phone,
             batting_style=batting_style, bowling_style=bowling_style, role=role)
    action = f"/players/{player_id}/edit"
    try:
        photo_path = await save_image(photo)
        services.update_player(db, player_id, _data(v), photo_path, force=bool(confirm_duplicate))
    except DuplicateWarning as e:
        return _form(request, action, "Edit player", v, str(e), e.matches, 409)
    except ValidationError as e:
        return _form(request, action, "Edit player", v, str(e), None, 400)
    flash(request, "Player updated.")
    return redirect(f"/players/{player_id}")


@router.post("/{player_id}/toggle")
def toggle(player_id: int, request: Request, db: Session = Depends(get_db)):
    p = db.get(Player, player_id)
    if not p:
        flash(request, "Player not found.", "err")
    else:
        services.set_player_active(db, player_id, not p.is_active)
        flash(request, f'{p.full_name} {"activated" if p.is_active else "deactivated"}.')
    return redirect("/players")