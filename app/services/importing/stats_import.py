from sqlalchemy import select

from app.models import HistoricalPlayerStat
from app.services import audit
from app.services.importing.base import ImportContext, RowError, RowResult, norm, parse_int
from app.services.importing.resolve import Resolver, audit_user, ensure_season, season_ref

NUMBER_FIELDS = (
    "matches", "batting_innings", "not_outs", "runs", "balls", "highest_score", "fours", "sixes",
    "bowling_innings", "balls_bowled", "runs_conceded", "wickets", "maidens",
)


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


def _plan_row(db, r, row, ctx, res, seen):
    p_ext, p_name = norm(row.get("player_id")), norm(row.get("player_name"))
    r.label = p_name or p_ext
    player = res.find_player(p_ext, p_name)
    if player is None:
        raise RowError(f"Unknown player '{p_name or p_ext}'. Import the players first.")
    season_name, season, year = season_ref(row, ctx, res)
    skey = season_name.lower()
    r.label = f"{player.full_name} ({season_name})"
    key = (player.id, skey)
    if key in seen:
        raise RowError(f"Same player and season as row {seen[key]} in this file. Add the numbers together first.")
    seen[key] = r.row_no

    team = None
    team_txt = norm(row.get("team_name"))
    if team_txt:
        team = res.find_team_any(team_txt)
        if team is None:
            r.warn(f"Unknown team '{team_txt}'; team left blank.")

    values: dict = {}
    for f in NUMBER_FIELDS:
        n = parse_int(row.get(f), f)
        if n is not None:
            values[f] = n
    if team is not None:
        values["team_id"] = team.id

    existing = None
    if season is not None:
        existing = db.scalar(select(HistoricalPlayerStat).where(
            HistoricalPlayerStat.player_id == player.id, HistoricalPlayerStat.season_id == season.id))

    merged = {f: getattr(existing, f) if existing else 0 for f in NUMBER_FIELDS}
    merged.update({k: v for k, v in values.items() if k in NUMBER_FIELDS})
    if merged["fours"] * 4 + merged["sixes"] * 6 > merged["runs"]:
        r.warn("Fours and sixes add up to more than the total runs; please check.")
    if merged["highest_score"] > merged["runs"]:
        r.warn("highest_score is more than total runs; please check.")
    if merged["not_outs"] > merged["batting_innings"]:
        r.warn("not_outs is more than batting innings; please check.")
    if merged["batting_innings"] > merged["matches"] > 0 or merged["bowling_innings"] > merged["matches"] > 0:
        r.warn("Innings are more than matches; please check.")

    if existing is None:
        if not values:
            raise RowError("No numbers to import in this row.")
        r.action = "create"
        r.payload = {"player_id": player.id, "season_name": season_name, "values": values}
        return
    changes = {k: v for k, v in values.items() if getattr(existing, k) != v}
    if "matches" in changes and existing.matches > changes["matches"]:
        del changes["matches"]  # 'matches' keeps the larger value, so batting/bowling files can be imported in any order
    if not changes:
        return  # identical -> unchanged
    r.action = "update"
    r.payload = {"stat_id": existing.id, "changes": changes}
    r.info("Existing totals will be updated: " + ", ".join(f"{k} {getattr(existing, k)} -> {v}" for k, v in changes.items()))


def apply(db, results, ctx: ImportContext) -> None:
    user = audit_user(ctx)
    for r in results:
        if not r.will_save:
            continue
        p = r.payload
        if r.action == "create":
            season = ensure_season(db, p["season_name"], ctx)
            stat = HistoricalPlayerStat(player_id=p["player_id"], season_id=season.id, **p["values"])
            db.add(stat)
            db.flush()
            audit.log(db, "historical_stat", stat.id, "import_create", None, audit.snapshot(stat), user)
        else:
            stat = db.get(HistoricalPlayerStat, p["stat_id"])
            old = audit.snapshot(stat)
            for k, v in p["changes"].items():
                setattr(stat, k, v)
            db.flush()
            audit.log(db, "historical_stat", stat.id, "import_update", old, audit.snapshot(stat), user)