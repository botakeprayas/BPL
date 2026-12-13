from sqlalchemy import and_, select

from app.models import HistoricalMatchSummary
from app.services import audit
from app.services.importing.base import (
    ImportContext,
    RowError,
    RowResult,
    norm,
    parse_date_text,
    parse_int,
    parse_overs,
)
from app.services.importing.mappers import map_result, map_stage
from app.services.importing.resolve import Resolver, audit_user, ensure_season, season_ref

_SCORE_FIELDS = ("team_a_runs", "team_a_wickets", "team_a_balls", "team_b_runs", "team_b_wickets", "team_b_balls")


def plan(db, rows, ctx: ImportContext, res: Resolver) -> list[RowResult]:
    out: list[RowResult] = []
    seen: dict[tuple, int] = {}
    for row_no, row in rows:
        r = RowResult(row_no, row)
        out.append(r)
        try:
            _plan_row(db, r, row, ctx, res, seen)
        except RowError as e:
            r.fail(str(e))
    return out


def _balls(row, side: str) -> int | None:
    from_balls = parse_int(row.get(f"{side}_balls"), f"{side}_balls")
    from_overs = parse_overs(row.get(f"{side}_overs"), f"{side}_overs")
    if from_balls is not None and from_overs is not None and from_balls != from_overs:
        raise RowError(f"{side}_overs ({row.get(f'{side}_overs')}) and {side}_balls ({from_balls}) disagree.")
    return from_balls if from_balls is not None else from_overs


def _plan_row(db, r, row, ctx, res, seen):
    ext = norm(row.get("match_id"))
    a_txt, b_txt = norm(row.get("team_a")), norm(row.get("team_b"))
    r.label = f"{a_txt} v {b_txt}" + (f" ({ext})" if ext else "")
    team_a, team_b = res.find_team_any(a_txt), res.find_team_any(b_txt)
    if team_a is None:
        raise RowError(f"Unknown team '{a_txt}'. Import the teams first.")
    if team_b is None:
        raise RowError(f"Unknown team '{b_txt}'. Import the teams first.")
    if team_a.id == team_b.id:
        raise RowError("team_a and team_b are the same team.")
    day = parse_date_text(row.get("date"), "date")
    if day is None:
        raise RowError("date is required.")
    season_name, season, year = season_ref(row, ctx, res)
    skey = season_name.lower()
    r.label = f"{team_a.name} v {team_b.name}, {day}" + (f" ({ext})" if ext else "")

    key = ("ext", skey, ext) if ext else ("nat", skey, day, team_a.id, team_b.id)
    if key in seen:
        raise RowError(f"Same match as row {seen[key]} in this file.")
    seen[key] = r.row_no

    fields = {
        "match_date": day, "external_id": ext or None, "venue": norm(row.get("venue")) or None,
        "team_a_id": team_a.id, "team_b_id": team_b.id,
        "team_a_runs": parse_int(row.get("team_a_runs"), "team_a_runs"),
        "team_a_wickets": parse_int(row.get("team_a_wickets"), "team_a_wickets"),
        "team_a_balls": _balls(row, "team_a"),
        "team_b_runs": parse_int(row.get("team_b_runs"), "team_b_runs"),
        "team_b_wickets": parse_int(row.get("team_b_wickets"), "team_b_wickets"),
        "team_b_balls": _balls(row, "team_b"),
    }
    stage, w = map_stage(row.get("stage"))
    if w:
        r.warn(w)
    fields["stage"] = stage

    winner_txt = norm(row.get("winner"))
    winner = None
    if winner_txt:
        winner = res.find_team_any(winner_txt)
        if winner is None or winner.id not in (team_a.id, team_b.id):
            raise RowError(f"winner '{winner_txt}' must be one of the two teams playing.")
    result, margin, w = map_result(row.get("result"))
    if w:
        r.warn(w)
    margin = norm(row.get("margin")) or margin
    if result is None and winner is not None:
        result = "win"
    if result == "win" and winner is None:
        r.warn("result is 'win' but no winner given; result left blank.")
        result = None
    fields.update({"winner_id": winner.id if winner else None, "result_type": result, "margin_text": margin or None})

    existing = None
    if season is not None:
        if ext:
            existing = db.scalar(select(HistoricalMatchSummary).where(
                HistoricalMatchSummary.season_id == season.id, HistoricalMatchSummary.external_id == ext))
        if existing is None:
            existing = db.scalar(select(HistoricalMatchSummary).where(
                HistoricalMatchSummary.season_id == season.id,
                HistoricalMatchSummary.match_date == day,
                and_(HistoricalMatchSummary.team_a_id == team_a.id, HistoricalMatchSummary.team_b_id == team_b.id)))
    if existing is None:
        r.action = "create"
        r.payload = {"season_name": season_name, "fields": fields}
        return
    changes = {k: v for k, v in fields.items() if v is not None and getattr(existing, k) != v}
    if not changes:
        return  # already imported, identical -> unchanged
    r.action = "update"
    r.payload = {"match_id": existing.id, "changes": changes}
    r.info("Existing record will be updated: " + ", ".join(
        f"{k} {getattr(existing, k)!s} -> {v!s}" for k, v in changes.items()))


def apply(db, results, ctx: ImportContext) -> None:
    user = audit_user(ctx)
    for r in results:
        if not r.will_save:
            continue
        p = r.payload
        if r.action == "create":
            season = ensure_season(db, p["season_name"], ctx)
            m = HistoricalMatchSummary(season_id=season.id, **p["fields"])
            db.add(m)
            db.flush()
            audit.log(db, "historical_match", m.id, "import_create", None, audit.snapshot(m), user)
        else:
            m = db.get(HistoricalMatchSummary, p["match_id"])
            old = audit.snapshot(m)
            for k, v in p["changes"].items():
                setattr(m, k, v)
            db.flush()
            audit.log(db, "historical_match", m.id, "import_update", old, audit.snapshot(m), user)