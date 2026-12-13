from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import services
from app.db import get_db
from app.deps import flash, int_or_none, redirect, require_admin
from app.models import Ball, Innings, Match, MatchPlayer, Player, RuleSet, ScorerAssignment, Season, Team
from app.services import ValidationError, corrections, fixture_service, match_service, scorer_assignment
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
        "scorer_assignments": db.scalars(
            select(ScorerAssignment).where(ScorerAssignment.match_id == match_id)
        ).all(),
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


@router.post("/{match_id}/scorer-assignment")
async def assign_scorer(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    try:
        scorer_assignment.assign(
            db,
            match_id,
            form.get("scorer_id", ""),
            form.get("scorer_label", ""),
        )
        flash(request, "Scorer assigned.")
    except ValidationError as e:
        flash(request, str(e), "err")
    return redirect(f"/matches/{match_id}")


@router.post("/{match_id}/scorer-assignment/remove")
async def remove_scorer(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    scorer_assignment.remove(db, match_id, form.get("scorer_id", ""))
    flash(request, "Scorer assignment removed.")
    return redirect(f"/matches/{match_id}")


@router.get("/{match_id}/corrections")
def corrections_page(match_id: int, request: Request, db: Session = Depends(get_db)):
    m = db.get(Match, match_id)
    if not m:
        flash(request, "Match not found.", "err")
        return redirect("/matches")
    innings = db.scalars(select(Innings).where(Innings.match_id == match_id).order_by(Innings.innings_no)).all()
    balls = {
        inn.id: db.scalars(select(Ball).where(Ball.innings_id == inn.id).order_by(Ball.seq_no)).all()
        for inn in innings
    }
    players = db.scalars(select(Player).order_by(Player.first_name, Player.last_name)).all()
    return templates.TemplateResponse(request, "match_corrections.html", {
        "m": m,
        "team_a": db.get(Team, m.team_a_id),
        "team_b": db.get(Team, m.team_b_id),
        "innings": innings,
        "balls": balls,
        "players": players,
        "match_players": db.scalars(select(MatchPlayer).where(
            MatchPlayer.match_id == match_id,
            MatchPlayer.is_playing.is_(True),
        )).all(),
        "history": corrections.correction_history(db, match_id),
        "page_title": f"Corrections - match #{match_id}",
    })


@router.get("/{match_id}/history")
def version_history(match_id: int, request: Request, db: Session = Depends(get_db)):
    m = db.get(Match, match_id)
    if not m:
        flash(request, "Match not found.", "err")
        return redirect("/matches")
    return templates.TemplateResponse(request, "match_history.html", {
        "m": m,
        "team_a": db.get(Team, m.team_a_id),
        "team_b": db.get(Team, m.team_b_id),
        "history": corrections.correction_history(db, match_id),
        "page_title": f"Version history - match #{match_id}",
    })


@router.post("/{match_id}/corrections/unlock")
def unlock(match_id: int, request: Request, reason: str = "", db: Session = Depends(get_db)):
    try:
        corrections.unlock_match(db, match_id, reason)
        flash(request, "Match unlocked for corrections.")
    except ValidationError as e:
        flash(request, str(e), "err")
    return redirect(f"/matches/{match_id}/corrections")


@router.post("/{match_id}/corrections/lock")
def lock(match_id: int, request: Request, reason: str = "", db: Session = Depends(get_db)):
    try:
        corrections.lock_match(db, match_id, reason)
        flash(request, "Match recomputed and locked.")
    except ValidationError as e:
        flash(request, str(e), "err")
    return redirect(f"/matches/{match_id}/corrections")


def _form_int(form, field):
    text = form.get(field)
    if text in (None, ""):
        return None
    try:
        return int(text)
    except (TypeError, ValueError):
        raise ValidationError(f"{field.replace('_', ' ').title()} must be a whole number.")


@router.post("/{match_id}/corrections/balls/{ball_id}/edit")
async def edit_ball(match_id: int, ball_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    try:
        values = {
            "over_no": _form_int(form, "over_no"),
            "ball_in_over": _form_int(form, "ball_in_over"),
            "legal_ball_flag": form.get("legal_ball_flag") == "1",
            "striker_id": _form_int(form, "striker_id"),
            "non_striker_id": _form_int(form, "non_striker_id"),
            "bowler_id": _form_int(form, "bowler_id"),
            "runs_off_bat": _form_int(form, "runs_off_bat") or 0,
            "extra_type": form.get("extra_type") or "none",
            "extra_runs": _form_int(form, "extra_runs") or 0,
            "wicket_type": form.get("wicket_type") or None,
            "player_out_id": _form_int(form, "player_out_id"),
            "fielder_id": _form_int(form, "fielder_id"),
            "is_free_hit": form.get("is_free_hit") == "1",
        }
        corrections.edit_ball(db, match_id, ball_id, values, form.get("reason", ""), "Admin")
        flash(request, "Ball corrected and totals recomputed.")
    except ValidationError as e:
        flash(request, str(e), "err")
    return redirect(f"/matches/{match_id}/corrections")


@router.post("/{match_id}/corrections/balls/insert")
async def insert_ball(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    try:
        values = {
            "over_no": _form_int(form, "over_no") or 0,
            "ball_in_over": _form_int(form, "ball_in_over") or 0,
            "legal_ball_flag": form.get("legal_ball_flag") == "1",
            "striker_id": _form_int(form, "striker_id"),
            "non_striker_id": _form_int(form, "non_striker_id"),
            "bowler_id": _form_int(form, "bowler_id"),
            "runs_off_bat": _form_int(form, "runs_off_bat") or 0,
            "extra_type": form.get("extra_type") or "none",
            "extra_runs": _form_int(form, "extra_runs") or 0,
            "wicket_type": form.get("wicket_type") or None,
            "player_out_id": _form_int(form, "player_out_id"),
            "fielder_id": _form_int(form, "fielder_id"),
            "is_free_hit": form.get("is_free_hit") == "1",
        }
        innings_id = _form_int(form, "innings_id")
        position = _form_int(form, "position") or 1
        corrections.insert_ball(db, match_id, innings_id or 0, position, values,
                                form.get("reason", ""), "Admin")
        flash(request, "Ball inserted and totals recomputed.")
    except ValidationError as e:
        flash(request, str(e), "err")
    return redirect(f"/matches/{match_id}/corrections")


@router.post("/{match_id}/corrections/balls/{ball_id}/delete")
async def delete_ball(match_id: int, ball_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    try:
        corrections.delete_ball(db, match_id, ball_id, form.get("reason", ""), "Admin")
        flash(request, "Ball deleted and totals recomputed.")
    except ValidationError as e:
        flash(request, str(e), "err")
    return redirect(f"/matches/{match_id}/corrections")


@router.post("/{match_id}/corrections/xi")
async def correct_xi(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    try:
        team_id = _form_int(form, "team_id")
        player_ids = [int(pid) for pid in form.getlist("player_ids") if pid.isdigit()]
        corrections.correct_playing_xi(db, match_id, team_id or 0, player_ids,
                                       form.get("reason", ""), "Admin")
        flash(request, "Playing XI corrected.")
    except ValidationError as e:
        flash(request, str(e), "err")
    return redirect(f"/matches/{match_id}/corrections")


@router.post("/{match_id}/corrections/toss")
async def correct_toss(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    try:
        corrections.correct_toss(db, match_id, _form_int(form, "winner_id") or 0,
                                 form.get("decision", ""), form.get("reason", ""), "Admin")
        flash(request, "Toss corrected.")
    except ValidationError as e:
        flash(request, str(e), "err")
    return redirect(f"/matches/{match_id}/corrections")