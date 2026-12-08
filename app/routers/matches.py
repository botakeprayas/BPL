from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import services
from app.db import get_db
from app.deps import flash, int_or_none, redirect, require_admin
from app.models import Match, RuleSet, Season, Team
from app.services import ValidationError, fixture_service, match_service
from app.services import ruleset_service as ruleset_rules
from app.templating import templates

router = APIRouter(prefix="/matches", dependencies=[Depends(require_admin)])

GROUP_LETTERS = ["A", "B", "C", "D", "E", "F", "G", "H"]


def _lookups(db):
    return {
        "seasons": services.list_seasons(db),
        "teams": services.list_teams(db, include_inactive=False),
        "rulesets": list(db.scalars(select(RuleSet).order_by(RuleSet.name))),
        "stages": match_service.STAGES,
    }


def _match_form(request, db, action, title, v, error=None, status=200, match=None):
    return templates.TemplateResponse(request, "match_form.html", {
        "action": action, "title": title, "v": v, "error": error, "match": match,
        "page_title": title, **_lookups(db)}, status_code=status)


def _values_from_match(m: Match) -> dict:
    return {"season_id": m.season_id, "team_a_id": m.team_a_id, "team_b_id": m.team_b_id,
            "ruleset_id": m.ruleset_id, "venue": m.venue or "", "stage": m.stage,
            "group_name": m.group_name or "",
            "scheduled_at": m.scheduled_at.strftime("%Y-%m-%dT%H:%M") if m.scheduled_at else ""}


async def _match_values(request: Request) -> dict:
    form = await request.form()
    keys = ("season_id", "team_a_id", "team_b_id", "ruleset_id", "venue", "scheduled_at", "stage", "group_name")
    return {k: form.get(k, "") for k in keys}


# ------------------------------------------------------------------ list
@router.get("")
def index(request: Request, season_id: str = "", status: str = "", db: Session = Depends(get_db)):
    seasons = services.list_seasons(db)
    season = db.get(Season, int(season_id)) if season_id.isdigit() else match_service.default_season(seasons)
    group = status if status in match_service.STATUS_GROUPS else ""
    matches = match_service.list_matches(db, season.id, group or None) if season else []
    return templates.TemplateResponse(request, "matches.html", {
        "seasons": seasons, "season": season, "matches": matches, "group": group,
        "counts": match_service.group_counts(db, season.id) if season else {},
        "teams": {t.id: t for t in db.scalars(select(Team))},
        "page_title": "Matches",
    })


# ------------------------------------------------------------------ create one match
@router.get("/new")
def new_form(request: Request, season_id: str = "", db: Session = Depends(get_db)):
    seasons = services.list_seasons(db)
    season = db.get(Season, int(season_id)) if season_id.isdigit() else match_service.default_season(seasons)
    v = {"season_id": season.id if season else "", "team_a_id": "", "team_b_id": "", "ruleset_id": "",
         "venue": "", "scheduled_at": "", "stage": "league", "group_name": ""}
    return _match_form(request, db, "/matches/new", "New match", v)


@router.post("/new")
async def create(request: Request, db: Session = Depends(get_db)):
    v = await _match_values(request)
    try:
        m = match_service.create_match(db, v)
    except ValidationError as e:
        return _match_form(request, db, "/matches/new", "New match", v, str(e), 400)
    flash(request, "Match created.")
    return redirect(f"/matches/{m.id}")


# ------------------------------------------------------------------ round-robin generator
def _generate_page(request, db, v, error=None, planned=None, status=200):
    teams = services.list_teams(db, include_inactive=False)
    return templates.TemplateResponse(request, "fixtures_generate.html", {
        "v": v, "error": error, "planned": planned, "status_code": status,
        "team_names": {t.id: t.name for t in teams}, "letters": GROUP_LETTERS,
        "page_title": "Generate fixtures", **_lookups(db)}, status_code=status)


@router.get("/generate")
def generate_form(request: Request, season_id: str = "", db: Session = Depends(get_db)):
    seasons = services.list_seasons(db)
    season = db.get(Season, int(season_id)) if season_id.isdigit() else match_service.default_season(seasons)
    v = {"season_id": season.id if season else "", "ruleset_id": "", "team_ids": [], "group_mode": "none",
         "groups": {}, "legs": "1", "start_at": "", "interval_minutes": "30", "matches_per_day": "", "venue": ""}
    return _generate_page(request, db, v)


@router.post("/generate")
async def generate(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    team_ids = [int(x) for x in form.getlist("team_ids") if x.isdigit()]
    use_groups = form.get("group_mode") == "groups"
    v = {
        "season_id": form.get("season_id", ""), "ruleset_id": form.get("ruleset_id", ""), "team_ids": team_ids,
        "group_mode": "groups" if use_groups else "none",
        "groups": {tid: form.get(f"group_{tid}", "") for tid in team_ids},
        "legs": form.get("legs", "1"), "start_at": form.get("start_at", ""),
        "interval_minutes": form.get("interval_minutes", ""), "matches_per_day": form.get("matches_per_day", ""),
        "venue": form.get("venue", ""),
    }
    try:
        season_id = int(v["season_id"]) if str(v["season_id"]).isdigit() else None
        if season_id is None:
            raise ValidationError("Choose a season.")
        planned = fixture_service.plan_fixtures(
            db, season_id, team_ids, groups=v["groups"] if use_groups else None,
            legs=int(v["legs"] or 1), start_at=match_service.parse_local_datetime(v["start_at"]),
            interval_minutes=int_or_none(v["interval_minutes"], "Minutes between matches"),
            matches_per_day=int_or_none(v["matches_per_day"], "Matches per day"),
        )
        if form.get("action") != "save":
            return _generate_page(request, db, v, planned=planned)
        if not str(v["ruleset_id"]).isdigit():
            raise ValidationError("Choose a rule set.")
        created, skipped = fixture_service.create_fixtures(db, season_id, int(v["ruleset_id"]), planned, v["venue"])
    except (ValidationError, ValueError) as e:
        return _generate_page(request, db, v, error=str(e), status=400)
    msg = f"Created {created} match(es)."
    if skipped:
        msg += f" {skipped} pairing(s) already had a match and were skipped."
    flash(request, msg)
    return redirect(f"/matches?season_id={season_id}")


# ------------------------------------------------------------------ one match
@router.get("/{match_id}")
def detail(match_id: int, request: Request, db: Session = Depends(get_db)):
    m = db.get(Match, match_id)
    if not m:
        flash(request, "Match not found.", "err")
        return redirect("/matches")
    active, _past = services.season_roster(db, m.season_id)
    squads = {tid: sorted([x for x in active if x.team_id == tid], key=lambda x: (x.jersey_no is None, x.jersey_no or 0))
              for tid in (m.team_a_id, m.team_b_id)}
    return templates.TemplateResponse(request, "match_detail.html", {
        "m": m, "season": db.get(Season, m.season_id), "team_a": db.get(Team, m.team_a_id),
        "team_b": db.get(Team, m.team_b_id), "rs": db.get(RuleSet, m.ruleset_id), "squads": squads,
        "history": match_service.match_history(db, m.id), "page_title": f"Match #{m.id}",
        "rule_rows": _rule_rows(db.get(RuleSet, m.ruleset_id)),
        "when_value": m.scheduled_at.strftime("%Y-%m-%dT%H:%M") if m.scheduled_at else "",
    })


def _rule_rows(rs: RuleSet):
    rows = []
    for f, label, _ in ruleset_rules.NUMBER_FIELDS:
        v = getattr(rs, f)
        rows.append((label, "No limit" if v is None else v))
    for f, label, _ in ruleset_rules.BOOL_FIELDS:
        rows.append((label, "Yes" if getattr(rs, f) else "No"))
    return rows


@router.get("/{match_id}/edit")
def edit_form(match_id: int, request: Request, db: Session = Depends(get_db)):
    m = db.get(Match, match_id)
    if not m:
        flash(request, "Match not found.", "err")
        return redirect("/matches")
    return _match_form(request, db, f"/matches/{m.id}/edit", f"Edit match #{m.id}", _values_from_match(m), match=m)


@router.post("/{match_id}/edit")
async def edit(match_id: int, request: Request, db: Session = Depends(get_db)):
    v = await _match_values(request)
    try:
        match_service.update_match(db, match_id, v)
    except ValidationError as e:
        return _match_form(request, db, f"/matches/{match_id}/edit", f"Edit match #{match_id}", v, str(e), 400,
                           match=db.get(Match, match_id))
    flash(request, "Match updated.")
    return redirect(f"/matches/{match_id}")


@router.post("/{match_id}/reschedule")
async def reschedule(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    try:
        match_service.reschedule_match(db, match_id, form.get("scheduled_at", ""), form.get("reason", ""))
        flash(request, "Match rescheduled.")
    except ValidationError as e:
        flash(request, str(e), "err")
    return redirect(f"/matches/{match_id}")


@router.post("/{match_id}/cancel")
async def cancel(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    try:
        match_service.cancel_match(db, match_id, form.get("reason", ""))
        flash(request, "Match cancelled.")
    except ValidationError as e:
        flash(request, str(e), "err")
    return redirect(f"/matches/{match_id}")


@router.post("/{match_id}/reinstate")
def reinstate(match_id: int, request: Request, db: Session = Depends(get_db)):
    try:
        match_service.reinstate_match(db, match_id)
        flash(request, "Match reinstated.")
    except ValidationError as e:
        flash(request, str(e), "err")
    return redirect(f"/matches/{match_id}")