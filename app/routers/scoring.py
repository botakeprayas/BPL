"""Scorer screens. Mobile first; every tap is an HTMX request that returns the whole #scorer block."""
import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import realtime
from app.config import get_settings
from app.db import get_db
from app.deps import redirect, require_scorer, scorer_identity
from app.models import Match, Player, Season, Team
from app.services import ValidationError, scorer_assignment, scorer_lock, scoring_service, start_service
from app.services.scoring_engine import Delivery, ScoringError
from app.templating import templates

router = APIRouter(prefix="/matches/{match_id}/score", dependencies=[Depends(require_scorer)])
home_router = APIRouter(prefix="/score", dependencies=[Depends(require_scorer)])
ERRORS = (ScoringError, ValidationError)  # DuplicateWarning is a ValidationError


def _int(v):
    return int(v) if v is not None and str(v).strip().isdigit() else None


def _sel(src):
    """The new batter / next bowler the scorer already picked (they travel with the next ball)."""
    return _int(src.get("nb")), _int(src.get("bw"))


def _is_admin(request) -> bool:
    return bool(request.session.get("admin"))


# ===================================================================== building a screen
def _pick_view(ctx, view, nb, bw):
    m, st = ctx.match, ctx.state
    if m.status == "completed":
        return "result"
    if m.status == "abandoned":
        return "closed"
    if m.status == "innings_break":
        return "break"
    if st.needs_new_batter and not nb:
        return "pick_batter"
    if st.needs_bowler and st.bowlers and not bw:
        return "pick_bowler"
    return view or "pad"


def _view_data(db, ctx, view, params):
    st, m = ctx.state, ctx.match
    if view == "pick_batter":
        return {"options": scoring_service.batter_options(ctx)}
    if view == "pick_bowler":
        return {"options": scoring_service.bowler_options(ctx)}
    if view == "extra":
        return {"kind": params.get("kind")}
    if view == "wicket_form":
        wt = params.get("type")
        found = next(((label, o) for t, label, o in scoring_service.WICKET_UI if t == wt), None)
        if found is None:
            return {"missing": True}
        return {"type": wt, "label": found[0], "ui": found[1], "fielders": scoring_service.fielder_options(ctx),
                "ball_labels": scoring_service.BALL_LABELS}
    if view == "change_bowler":
        return {"options": scoring_service.bowler_options(ctx, exclude=st.bowler_id)}
    if view == "substitute":
        playing = {p.id for p in scoring_service.match_players(db, m.id)}
        return {"teams": [(t, ctx.team_names[t]) for t in (m.team_a_id, m.team_b_id)],
                "players": [p for p in db.scalars(select(Player).where(Player.is_active.is_(True))
                                                  .order_by(Player.first_name)) if p.id not in playing]}
    if view == "break":
        plan = scoring_service.next_innings_plan(ctx)
        if plan is None:
            return {}
        return {"plan": plan, "batters": start_service.playing_players(db, m.id, plan["batting_team_id"]),
                "bowlers": start_service.playing_players(db, m.id, plan["bowling_team_id"]),
                "lines": scoring_service.summary_lines(ctx)}
    if view == "result":
        return {"lines": scoring_service.summary_lines(ctx), "players": scoring_service.match_players(db, m.id),
                "pom": db.get(Player, m.player_of_match_id) if m.player_of_match_id else None,
                "winner": ctx.team_names.get(m.winner_id)}
    if view == "revise":
        inn = ctx.innings
        return {"chasing": inn.innings_no in (2, 4), "overs_limit": inn.overs_limit, "target": st.target,
                "balls": st.legal_balls,
                "max_overs": ctx.rules.super_over_overs if inn.is_super_over else ctx.rules.overs_per_innings}
    return {}


def _screen(request, db, match_id, *, view=None, nb=None, bw=None, error=None, notice=None, params=None):
    try:
        ctx = scoring_service.load(db, match_id)
    except ValidationError:  # unknown match id
        return redirect("/score")
    m = ctx.match
    if ctx.innings is None or m.status in ("scheduled", "toss"):
        return redirect(f"/matches/{m.id}/start")
    st = ctx.state
    owner, label = scorer_identity(request)
    if not scorer_assignment.is_allowed(db, m.id, owner, _is_admin(request)):
        return templates.TemplateResponse(
            request,
            "_scorer.html" if request.headers.get("HX-Request") else "score.html",
            {"m": m, "state": st, "innings": ctx.innings, "names": ctx.names,
             "team_names": ctx.team_names, "rules": ctx.rules, "view": "not_assigned",
             "x": {}, "error": "This match is assigned to another scorer.", "notice": None,
             "rid": uuid.uuid4().hex, "nb": None, "bw": None,
             "is_admin": _is_admin(request), "page_title": "Scoring"},
        )
    lock = scorer_lock.acquire(db, m.id, owner, label, ttl=get_settings().scorer_lock_seconds)
    db.commit()
    st = ctx.state
    data: dict = {}
    if not lock.ok:
        view, data = "locked", {"holder": lock.holder_label, "idle": lock.idle_seconds}
    else:
        nb = nb if st.needs_new_batter else None
        bw = bw if (st.needs_bowler and st.bowlers) else None
        view = _pick_view(ctx, view, nb, bw)
        if view in ("revise", "end_match") and not _is_admin(request):
            error, view = "Only an admin can change overs or end a match.", "more"
        data = _view_data(db, ctx, view, params or {})
    context = {
        "m": m, "state": st, "innings": ctx.innings, "names": ctx.names, "team_names": ctx.team_names,
        "rules": ctx.rules, "view": view, "x": data, "error": error, "notice": notice, "rid": uuid.uuid4().hex,
        "nb": nb, "bw": bw, "is_admin": _is_admin(request), "page_title": "Scoring",
    }
    template = "_scorer.html" if request.headers.get("HX-Request") else "score.html"
    return templates.TemplateResponse(request, template, context)


def _run(request, db, match_id, action, *, nb=None, bw=None, back_view=None, back_params=None):
    """Run one scoring action under the match lock. Returns the next screen (200 even on a rule error, so
    HTMX shows the message in place)."""
    owner, label = scorer_identity(request)
    try:
        ctx = scoring_service.load(db, match_id)
    except ValidationError:
        return redirect("/score")
    if not scorer_assignment.is_allowed(db, ctx.match.id, owner, _is_admin(request)):
        return _screen(request, db, match_id, error="This match is assigned to another scorer.")
    lock = scorer_lock.acquire(db, ctx.match.id, owner, label, ttl=get_settings().scorer_lock_seconds)
    error = notice = None
    if lock.ok:
        try:
            notice = action(ctx, label)
            db.commit()
            nb = bw = None
            realtime.manager.notify(match_id)  # spectators' pages refresh within a moment
        except ERRORS as e:
            db.rollback()
            error = str(e)
    else:
        db.commit()
    return _screen(request, db, match_id, view=back_view if error else None, nb=nb, bw=bw, error=error,
                   notice=notice, params=back_params)


# ===================================================================== pages
@router.get("")
def page(match_id: int, request: Request, db: Session = Depends(get_db)):
    return _screen(request, db, match_id)


@router.get("/screen")
def screen(match_id: int, request: Request, db: Session = Depends(get_db)):
    nb, bw = _sel(request.query_params)
    return _screen(request, db, match_id, nb=nb, bw=bw)


@router.get("/extra/{kind}")
def extra(match_id: int, kind: str, request: Request, db: Session = Depends(get_db)):
    nb, bw = _sel(request.query_params)
    view = "extra" if kind in ("wide", "noball", "bye", "legbye") else None
    return _screen(request, db, match_id, view=view, nb=nb, bw=bw, params={"kind": kind})


@router.get("/wicket")
def wicket_page(match_id: int, request: Request, db: Session = Depends(get_db)):
    nb, bw = _sel(request.query_params)
    wt = request.query_params.get("type")
    return _screen(request, db, match_id, view="wicket_form" if wt else "wicket_type", nb=nb, bw=bw,
                   params={"type": wt})


@router.get("/more")
def more(match_id: int, request: Request, db: Session = Depends(get_db)):
    nb, bw = _sel(request.query_params)
    return _screen(request, db, match_id, view="more", nb=nb, bw=bw)


@router.get("/change/{kind}")
def change_page(match_id: int, kind: str, request: Request, db: Session = Depends(get_db)):
    nb, bw = _sel(request.query_params)
    view = {"bowler": "change_bowler", "retire": "retire", "substitute": "substitute",
            "revise": "revise", "end": "end_match"}.get(kind)
    return _screen(request, db, match_id, view=view, nb=nb, bw=bw)


@router.get("/heartbeat")
def heartbeat(match_id: int, request: Request, db: Session = Depends(get_db)):
    if db.get(Match, match_id) is None:
        return Response(status_code=404)
    owner, label = scorer_identity(request)
    scorer_lock.acquire(db, match_id, owner, label, ttl=get_settings().scorer_lock_seconds)
    db.commit()
    return Response(status_code=204)


# ===================================================================== actions
@router.post("/ball")
async def ball(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    nb, bw = _sel(form)

    def act(ctx, who):
        d = scoring_service.delivery_from_act(form.get("act", ""), ctx.rules)
        scoring_service.attach_selections(ctx, d, nb, bw)
        if not scoring_service.record(db, ctx, d, form.get("rid", ""), who):
            return "That tap was already recorded."

    return _run(request, db, match_id, act, nb=nb, bw=bw)


@router.post("/wicket")
async def wicket(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    nb, bw = _sel(form)

    def act(ctx, who):
        d = scoring_service.wicket_delivery(ctx.rules, form.get("wtype", ""), _int(form.get("out")),
                                            _int(form.get("fielder")), _int(form.get("runs")) or 0,
                                            form.get("ball") or "none")
        scoring_service.attach_selections(ctx, d, nb, bw)
        if not scoring_service.record(db, ctx, d, form.get("rid", ""), who):
            return "That tap was already recorded."

    return _run(request, db, match_id, act, nb=nb, bw=bw, back_view="wicket_form",
                back_params={"type": form.get("wtype")})


@router.post("/undo")
async def undo(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()

    def act(ctx, who):
        if not scoring_service.undo_last(db, ctx, form.get("rid", ""), who):
            return "That tap was already recorded."
        return "Last ball undone."

    return _run(request, db, match_id, act)


def _change(db, form, delivery_for):
    """A mid-innings change that is recorded as a special entry in the ball log."""
    def act(ctx, who):
        if not scoring_service.record(db, ctx, delivery_for(ctx), form.get("rid", ""), who):
            return "That tap was already recorded."
    return act


@router.post("/change/swap")
async def swap(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    return _run(request, db, match_id, _change(db, form, lambda ctx: Delivery(swap_batters=True)))


@router.post("/change/bowler")
async def change_bowler(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    bid = _int(form.get("bowler_id"))
    return _run(request, db, match_id, _change(db, form, lambda ctx: Delivery(replace_bowler_id=bid)),
                back_view="change_bowler")


@router.post("/change/retire")
async def retire(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()

    def delivery_for(ctx):
        how = form.get("how")
        if how not in ("retired_hurt", "retired_out"):
            raise ScoringError("Choose retired hurt or retired out.")
        return Delivery(wicket_type=how, player_out_id=_int(form.get("who")))

    return _run(request, db, match_id, _change(db, form, delivery_for), back_view="retire")


@router.post("/change/substitute")
async def substitute(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()

    def act(ctx, who):
        p = scoring_service.add_substitute(
            db, match_id, _int(form.get("team_id")) or 0, form.get("rid", ""), _int(form.get("player_id")),
            {"first_name": form.get("first_name", ""), "last_name": form.get("last_name", "")},
            force=bool(form.get("confirm_duplicate")), user=who)
        return f"{p.full_name} added to the team." if p else "That tap was already recorded."

    return _run(request, db, match_id, act, back_view="substitute")


@router.post("/next-innings")
async def next_innings(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()

    def act(ctx, who):
        admin = _is_admin(request)  # only an admin may start the innings with reduced overs / a hand-set target
        inn = scoring_service.start_next_innings(
            db, ctx, _int(form.get("striker_id")) or 0, _int(form.get("non_striker_id")) or 0,
            _int(form.get("bowler_id")) or 0, form.get("rid", ""), who,
            overs_limit=_int(form.get("overs_limit")) if admin else None,
            target=_int(form.get("target")) if admin else None,
            reason=form.get("reason") if admin else None)
        return "Innings started." if inn else "That tap was already recorded."

    return _run(request, db, match_id, act)


@router.post("/pom")
async def player_of_match(match_id: int, request: Request, db: Session = Depends(get_db)):
    form = await request.form()

    def act(ctx, who):
        scoring_service.set_player_of_match(db, match_id, _int(form.get("player_id")) or 0, form.get("rid", ""), who)
        return "Player of the match saved."

    return _run(request, db, match_id, act)


@router.post("/takeover")
def takeover(match_id: int, request: Request, db: Session = Depends(get_db)):
    """Take the scoring lock. Anyone can once the holder has been idle too long; only an admin can force it."""
    if db.get(Match, match_id) is None:
        return redirect("/score")
    owner, label = scorer_identity(request)
    scorer_lock.acquire(db, match_id, owner, label, ttl=get_settings().scorer_lock_seconds, force=_is_admin(request))
    db.commit()
    return _screen(request, db, match_id)


@router.post("/reopen")
async def reopen(match_id: int, request: Request, db: Session = Depends(get_db)):
    if not _is_admin(request):
        return _screen(request, db, match_id, error="Only an admin can reopen a completed match.")
    owner, label = scorer_identity(request)
    try:
        form = await request.form()
        reason = form.get("reason") or None
        scoring_service.reopen_match(db, match_id, label, reason)
    except ERRORS as e:
        db.rollback()
        return _screen(request, db, match_id, error=str(e))
    realtime.manager.notify(match_id)
    return _screen(request, db, match_id, notice="Match reopened. You can undo the last ball now.")


# ===================================================================== scorer home
@home_router.get("")
def scorer_home(request: Request, db: Session = Depends(get_db)):
    matches = db.scalars(select(Match).where(Match.status.in_(("scheduled", "toss", "live", "innings_break")))
                         .order_by(Match.scheduled_at, Match.id)).all()
    return templates.TemplateResponse(request, "scorer_home.html", {
        "matches": matches, "teams": {t.id: t.name for t in db.scalars(select(Team))},
        "seasons": {s.id: s.name for s in db.scalars(select(Season))}, "page_title": "Score"})