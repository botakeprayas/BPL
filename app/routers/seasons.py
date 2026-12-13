from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy.orm import Session

from app import services
from app.db import get_db
from app.deps import flash, int_or_none, parse_date, redirect, require_admin
from app.models import Season, TeamMembership
from app.services import ValidationError
from app.templating import templates

router = APIRouter(prefix="/seasons", dependencies=[Depends(require_admin)])


def _try(request, fn, ok_msg):
    try:
        fn()
        flash(request, ok_msg)
    except (ValidationError, ValueError) as e:
        flash(request, str(e), "err")


@router.get("")
def index(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(request, "seasons.html",
                                      {"seasons": services.list_seasons(db), "statuses": services.SEASON_STATUSES})


@router.post("")
def create(request: Request, name: str = Form(""), year: str = Form(""), start_date: str = Form(""),
           end_date: str = Form(""), status: str = Form("upcoming"), db: Session = Depends(get_db)):
    def go():
        services.create_season(db, name, int_or_none(year, "Year") or 0, parse_date(start_date),
                               parse_date(end_date), status)
    _try(request, go, "Season created.")
    return redirect("/seasons")


@router.post("/{season_id}/status")
def set_status(season_id: int, request: Request, status: str = Form(""), db: Session = Depends(get_db)):
    _try(request, lambda: services.set_season_status(db, season_id, status), "Season status updated.")
    return redirect("/seasons")


@router.post("/{season_id}/tie-breakers")
def set_tie_breakers(season_id: int, request: Request,
                     tie_breaker_order: str = Form("nrr,head_to_head,wins"),
                     db: Session = Depends(get_db)):
    _try(request, lambda: services.set_tie_breakers(db, season_id, tie_breaker_order),
         "Tie-breaker order updated.")
    return redirect(f"/seasons/{season_id}")


@router.get("/{season_id}")
def detail(season_id: int, request: Request, db: Session = Depends(get_db)):
    season = db.get(Season, season_id)
    if not season:
        flash(request, "Season not found.", "err")
        return redirect("/seasons")
    active, past = services.season_roster(db, season_id)
    assigned = {m.player_id for m in active}
    unassigned = [p for p in services.list_players(db, status="active") if p.id not in assigned]
    return templates.TemplateResponse(request, "season_detail.html", {
        "season": season, "active": active, "past": past, "unassigned": unassigned,
        "teams": services.list_teams(db, include_inactive=False),
    })


@router.post("/{season_id}/assign")
def assign(season_id: int, request: Request, player_id: int = Form(...), team_id: int = Form(...),
           jersey_no: str = Form(""), joined_on: str = Form(""), db: Session = Depends(get_db)):
    def go():
        services.assign_player(db, player_id, team_id, season_id, int_or_none(jersey_no, "Jersey"),
                               parse_date(joined_on))
    _try(request, go, "Player assigned.")
    return redirect(f"/seasons/{season_id}")


@router.post("/{season_id}/transfer")
def transfer(season_id: int, request: Request, player_id: int = Form(...), to_team_id: int = Form(...),
             jersey_no: str = Form(""), on_date: str = Form(""), db: Session = Depends(get_db)):
    def go():
        services.transfer_player(db, player_id, to_team_id, season_id, parse_date(on_date),
                                 int_or_none(jersey_no, "Jersey"))
    _try(request, go, "Player transferred. Old team record is kept in history.")
    return redirect(f"/seasons/{season_id}")


@router.post("/memberships/{membership_id}/roles")
def roles(membership_id: int, request: Request, jersey_no: str = Form(""), role: str = Form("none"),
          db: Session = Depends(get_db)):
    m = db.get(TeamMembership, membership_id)
    if not m:
        flash(request, "Membership not found.", "err")
        return redirect("/seasons")
    _try(request, lambda: services.set_roles(db, membership_id, int_or_none(jersey_no, "Jersey"), role), "Saved.")
    return redirect(f"/seasons/{m.season_id}")