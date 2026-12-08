"""Public Match Center: turns a loaded match (scoring_service.Ctx) into plain data for the public pages,
the printable scorecard, the PDF and the image. Everything here is read-only and derived from the ball events."""
from __future__ import annotations

from sqlalchemy import func, select

from app.models import Ball, Innings, Match, Season, Team
from app.services import scorecard as sc
from app.services import scoring_service
from app.services.commentary import build_commentary, chart_data, newest_first

TABS = ("live", "scorecard", "commentary", "summary")


def qr_available() -> bool:
    try:
        import segno  # noqa: F401
    except ImportError:
        return False
    return True


def _nm(ctx, pid) -> str:
    return ctx.names.get(pid, f"#{pid}") if pid is not None else "-"


def _team(ctx, tid) -> str:
    return ctx.team_names.get(tid, "?")


def _chase(ctx) -> str | None:
    st = ctx.state
    if ctx.match.status == "live" and st is not None and st.target:
        return f"Need {st.required_runs} from {st.balls_left} balls"
    return None


def _result_text(m) -> str | None:
    """The result line: a win/tie, or 'No result (rain)' / 'Abandoned (...)'."""
    return m.margin_text if m.status in ("completed", "abandoned") else None


def _toss_text(ctx) -> str | None:
    m = ctx.match
    if not m.toss_winner_id:
        return None
    return f"{_team(ctx, m.toss_winner_id)} won the toss and chose to {'bat' if m.toss_decision == 'bat' else 'bowl'}"


def header(ctx) -> dict:
    m = ctx.match
    a, b = _team(ctx, m.team_a_id), _team(ctx, m.team_b_id)
    return {"title": f"{a} v {b}", "status": m.status, "lines": scoring_service.summary_lines(ctx),
            "result": _result_text(m), "venue": m.venue, "when": m.scheduled_at, "stage": m.stage, "chase": _chase(ctx)}


def _batter_row(st, pid, on_strike: bool) -> dict:
    b = st.batters[pid]
    return {"name": st.info.names.get(pid, f"#{pid}"), "runs": b.runs, "balls": b.balls, "fours": b.fours,
            "sixes": b.sixes, "sr": b.strike_rate, "on_strike": on_strike}


def live_panel(ctx) -> dict | None:
    st = ctx.state
    if st is None:
        return None
    info = st.info
    team = _team(ctx, info.batting_team_id)
    batters = [_batter_row(st, pid, on) for pid, on in ((st.striker_id, True), (st.non_striker_id, False))
               if pid is not None and pid in st.batters]
    bid = st.bowler_id or st.last_over_bowler_id or info.opening_bowler_id
    bs = st.bowlers.get(bid)
    ov = st.over_summaries[-1] if st.over_summaries else None
    part = st.current_partnership
    status = {"live": "Live", "innings_break": "Innings break", "completed": ctx.match.margin_text or "Match finished",
              "abandoned": ctx.match.margin_text or "Match abandoned"}.get(ctx.match.status, "")
    return {
        "team": team, "innings_no": info.innings_no, "super": info.is_super_over, "runs": st.runs, "wickets": st.wickets,
        "overs": st.overs, "total_overs": st.total_overs, "crr": st.run_rate, "target": st.target,
        "required_runs": st.required_runs, "rrr": st.required_rate, "balls_left": st.balls_left,
        "free_hit": st.free_hit_next and ctx.match.status == "live", "status_text": status, "batters": batters,
        "bowler": {"name": _nm(ctx, bid), "overs": bs.overs, "maidens": bs.maidens, "runs": bs.runs,
                   "wickets": bs.wickets, "econ": bs.economy} if bs else None,
        "chips": ov.labels if ov else [], "chips_title": ("Last over" if st.over_complete else "This over") if ov else "",
        "over_number": ov.number if ov else 0,
        "partnership": {"runs": part.runs, "balls": part.balls,
                        "names": " & ".join(_nm(ctx, i) for i in part.batter_ids if i is not None)} if part else None,
        "recent": newest_first(build_commentary(st, team))[:8],
    }


def scorecard(ctx) -> list[dict]:
    return sc.innings_cards(ctx.states, ctx.team_names, ctx.revisions)


def commentary_view(ctx, innings_no: int | None) -> dict:
    states = ctx.states
    options = [{"no": s.info.innings_no, "label": sc.innings_title(s, ctx.team_names)} for s in states]
    chosen = next((s for s in states if s.info.innings_no == innings_no), states[-1] if states else None)
    if chosen is None:
        return {"options": [], "selected": None, "entries": []}
    team = _team(ctx, chosen.info.batting_team_id)
    return {"options": options, "selected": chosen.info.innings_no,
            "entries": newest_first(build_commentary(chosen, team))}


def summary(ctx) -> dict:
    m = ctx.match
    revisions = [{"title": sc.innings_title(s, ctx.team_names), "text": sc.revision_text(s.info, ctx.revisions.get(s.info.innings_no))}
                 for s in ctx.states if ctx.revisions.get(s.info.innings_no)]
    return {"result": _result_text(m), "toss": _toss_text(ctx), "venue": m.venue, "when": m.scheduled_at, "stage": m.stage,
            "pom": ctx.names.get(m.player_of_match_id) if m.player_of_match_id else None,
            "lines": scoring_service.summary_lines(ctx), "top": sc.top_performers(ctx.states, ctx.team_names),
            "revisions": [r for r in revisions if r["text"]], "chart": chart_data(ctx.states, ctx.team_names)}


def export_payload(db, ctx) -> dict:
    """Everything the PDF, the image and the printable scorecard need (see scorecard.export_data)."""
    m = ctx.match
    season = db.get(Season, m.season_id)
    match = {"title": header(ctx)["title"], "season": season.name if season else None, "stage": m.stage, "venue": m.venue,
             "when": m.scheduled_at, "status": m.status, "result": _result_text(m), "toss": _toss_text(ctx),
             "pom": ctx.names.get(m.player_of_match_id) if m.player_of_match_id else None}
    return sc.export_data(match, ctx.states, ctx.team_names, ctx.revisions)


def version(db, match_id: int) -> str:
    """A short string that changes whenever anything a spectator can see changes (cheap: a few counts)."""
    m = db.get(Match, match_id)
    if m is None:
        return ""
    rows = db.execute(select(Ball.is_deleted, func.count()).join(Innings, Innings.id == Ball.innings_id)
                      .where(Innings.match_id == match_id).group_by(Ball.is_deleted)).all()
    active = sum(c for deleted, c in rows if not deleted)
    deleted = sum(c for deleted, c in rows if deleted)
    n_inn, overs, target = db.execute(select(func.count(), func.coalesce(func.sum(Innings.overs_limit), 0),
                                             func.coalesce(func.sum(Innings.target_override), 0))
                                      .where(Innings.match_id == match_id)).one()
    return f"{m.status}.{n_inn}.{active}.{deleted}.{m.player_of_match_id or 0}.{overs}.{target}"


def match_lists(db) -> dict:
    """The /live page: matches on now, coming up, and just finished."""
    def pick(statuses, order, limit):
        return db.scalars(select(Match).where(Match.status.in_(statuses)).order_by(*order).limit(limit)).all()

    teams = {t.id: t.name for t in db.scalars(select(Team))}

    def card(m, with_score: bool) -> dict:
        lines, chase = [], None
        if with_score:
            ctx = scoring_service.load(db, m.id)
            lines, chase = scoring_service.summary_lines(ctx), _chase(ctx)
        return {"id": m.id, "title": f"{teams.get(m.team_a_id, '?')} v {teams.get(m.team_b_id, '?')}", "status": m.status,
                "when": m.scheduled_at, "venue": m.venue, "stage": m.stage, "lines": lines, "chase": chase,
                "result": _result_text(m)}

    return {
        "live": [card(m, True) for m in pick(("live", "innings_break"), (Match.scheduled_at, Match.id), 20)],
        "upcoming": [card(m, False) for m in pick(("scheduled", "toss"), (Match.scheduled_at, Match.id), 10)],
        "recent": [card(m, True) for m in pick(("completed",), (Match.id.desc(),), 6)],
    }