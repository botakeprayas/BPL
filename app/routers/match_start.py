from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import flash, redirect, require_admin
from app.models import Match, Player, Team
from app.services import DuplicateWarning, ValidationError, start_service
from app.templating import templates

router = APIRouter(prefix="/matches", dependencies=[Depends(require_admin)])


def _url(match_id: int, step: str) -> str:
    return {"squads": f"/matches/{match_id}/start/squads", "toss": f"/matches/{match_id}/start/toss",
            "openers": f"/matches/{match_id}/start/openers", "score": f"/matches/{match_id}/score",
            "closed": f"/matches/{match_id}"}[step]


def _guard(db, request, match_id: int, page: str):
    """Returns (match, None) if this wizard page is allowed now, else (None, redirect to the right page)."""
    m = db.get(Match, match_id)
    if not m:
        flash(request, "Match not found.", "err")
        return None, redirect("/matches")
    step = start_service.wizard_step(db, m)
    if step == "closed":
        flash(request, "This match is cancelled or finished.", "err")
        return None, redirect(_url(m.id, "closed"))
    ok = {
        "squads": m.status in start_service.EDITABLE_STATUSES,
        "toss": m.status in start_service.EDITABLE_STATUSES and start_service.xi_complete(db, m),
        "openers": m.status == "toss",
        "score": m.status in ("live", "innings_break"),
    }[page]
    if not ok:
        if page == "toss":
            flash(request, "Select the playing XI for both teams first.", "err")
        return None, redirect(_url(m.id, step))
    return m, None


# ------------------------------------------------------------------ entry point
@router.get("/{match_id}/start")
def start(match_id: int, request: Request, db: Session = Depends(get_db)):
    m = db.get(Match, match_id)
    if not m:
        flash(request, "Match not found.", "err")
        return redirect("/matches")
    step = start_service.wizard_step(db, m)
    if step == "closed":
        flash(request, "This match is cancelled or finished.", "err")
    return redirect(_url(m.id, step))


# ------------------------------------------------------------------ step 1: playing XI
def _squads_page(request, db, m, override=None, error=None, notice=None, add_state=None, status=200):
    teams = []
    for tid in start_service.team_ids(m):
        pool = start_service.team_pool(db, m, tid)
        if override is not None:  # keep what the person just ticked
            for c in pool:
                c.selected = c.player.id in override.get(tid, set())
        teams.append({"team": db.get(Team, tid), "pool": pool, "count": sum(c.selected for c in pool),
                      "options": start_service.add_options(db, m, tid)})
    return templates.TemplateResponse(request, "match_start_squads.html", {
        "m": m, "teams": teams, "need": start_service.required_players(db, m), "step_no": 1,
        "error": error, "notice": notice, "add_state": add_state or {}, "page_title": "Playing XI",
    }, status_code=status)


async def _ticks(request, m) -> dict:
    form = await request.form()
    return {tid: {int(x) for x in form.getlist(f"xi_{tid}") if x.isdigit()} for tid in start_service.team_ids(m)}, form


@router.get("/{match_id}/start/squads")
def squads(match_id: int, request: Request, db: Session = Depends(get_db)):
    m, go = _guard(db, request, match_id, "squads")
    return go or _squads_page(request, db, m)


@router.post("/{match_id}/start/squads")
async def squads_save(match_id: int, request: Request, db: Session = Depends(get_db)):
    m, go = _guard(db, request, match_id, "squads")
    if go:
        return go
    ticks, _form = await _ticks(request, m)
    try:
        start_service.save_playing_xis(db, m.id, {t: sorted(ids) for t, ids in ticks.items()})
    except ValidationError as e:
        return _squads_page(request, db, m, override=ticks, error=str(e), status=400)
    flash(request, "Playing XI saved.")
    return redirect(_url(m.id, "toss"))


@router.post("/{match_id}/start/add-player")
async def add_player(match_id: int, request: Request, db: Session = Depends(get_db)):
    m, go = _guard(db, request, match_id, "squads")
    if go:
        return go
    ticks, form = await _ticks(request, m)
    team_id = int(form.get("team_id", 0) or 0)
    first, last = form.get("first_name", ""), form.get("last_name", "")
    state = {"team_id": team_id, "first_name": first, "last_name": last}
    pid = form.get("player_id", "")
    try:
        player = start_service.add_last_minute_player(
            db, m.id, team_id, int(pid) if pid.isdigit() else None,
            {"first_name": first, "last_name": last} if first.strip() else None,
            force=bool(form.get("confirm_duplicate")))
    except DuplicateWarning as e:
        state["duplicate"] = True
        return _squads_page(request, db, m, override=ticks, error=f"{e} If this is a different person, tick the box and add again.",
                            add_state=state, status=409)
    except ValidationError as e:
        return _squads_page(request, db, m, override=ticks, error=str(e), add_state=state, status=400)
    return _squads_page(request, db, m, override=ticks,
                        notice=f"{player.full_name} added to the list. Tick them in the XI (and untick someone if the team is full).")


# ------------------------------------------------------------------ step 2: toss
def _toss_page(request, db, m, error=None, status=200):
    return templates.TemplateResponse(request, "match_start_toss.html", {
        "m": m, "team_a": db.get(Team, m.team_a_id), "team_b": db.get(Team, m.team_b_id),
        "step_no": 2, "error": error, "page_title": "Toss"}, status_code=status)


@router.get("/{match_id}/start/toss")
def toss(match_id: int, request: Request, db: Session = Depends(get_db)):
    m, go = _guard(db, request, match_id, "toss")
    return go or _toss_page(request, db, m)


@router.post("/{match_id}/start/toss")
async def toss_save(match_id: int, request: Request, db: Session = Depends(get_db)):
    m, go = _guard(db, request, match_id, "toss")
    if go:
        return go
    form = await request.form()
    winner = form.get("winner", "")
    try:
        start_service.record_toss(db, m.id, int(winner) if winner.isdigit() else 0, form.get("decision", ""))
    except ValidationError as e:
        return _toss_page(request, db, m, str(e), 400)
    flash(request, "Toss recorded. Innings 1 is ready.")
    return redirect(_url(m.id, "openers"))


# ------------------------------------------------------------------ step 3: openers
def _openers_page(request, db, m, error=None, status=200):
    inn = start_service.first_innings(db, m.id)
    return templates.TemplateResponse(request, "match_start_openers.html", {
        "m": m, "innings": inn, "batting_team": db.get(Team, inn.batting_team_id),
        "bowling_team": db.get(Team, inn.bowling_team_id),
        "batters": start_service.playing_players(db, m.id, inn.batting_team_id),
        "bowlers": start_service.playing_players(db, m.id, inn.bowling_team_id),
        "step_no": 3, "error": error, "page_title": "Openers"}, status_code=status)


@router.get("/{match_id}/start/openers")
def openers(match_id: int, request: Request, db: Session = Depends(get_db)):
    m, go = _guard(db, request, match_id, "openers")
    return go or _openers_page(request, db, m)


@router.post("/{match_id}/start/openers")
async def openers_save(match_id: int, request: Request, db: Session = Depends(get_db)):
    m, go = _guard(db, request, match_id, "openers")
    if go:
        return go
    form = await request.form()
    ids = [int(form.get(k, 0)) if str(form.get(k, "")).isdigit() else 0
           for k in ("striker_id", "non_striker_id", "bowler_id")]
    try:
        start_service.start_play(db, m.id, *ids)
    except ValidationError as e:
        return _openers_page(request, db, m, str(e), 400)
    flash(request, "Match is live.")
    return redirect(_url(m.id, "score"))


# ------------------------------------------------------------------ scoring screen (balls are added in Phase 6)
@router.get("/{match_id}/score")
def score(match_id: int, request: Request, db: Session = Depends(get_db)):
    m, go = _guard(db, request, match_id, "score")
    if go:
        return go
    inn = start_service.first_innings(db, m.id)
    return templates.TemplateResponse(request, "match_score.html", {
        "m": m, "innings": inn, "batting_team": db.get(Team, inn.batting_team_id),
        "bowling_team": db.get(Team, inn.bowling_team_id), "score": start_service.innings_score(db, inn.id),
        "striker": db.get(Player, inn.opening_striker_id), "non_striker": db.get(Player, inn.opening_non_striker_id),
        "bowler": db.get(Player, inn.opening_bowler_id), "page_title": "Scoring"})