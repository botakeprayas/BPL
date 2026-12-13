from datetime import date

from sqlalchemy import select

from app.models import TeamMembership
from app.services import audit
from app.services.importing.base import (
    ImportContext,
    RowError,
    RowResult,
    norm,
    parse_bool,
    parse_date_text,
    parse_int,
)
from app.services.importing.resolve import Resolver, audit_user, ensure_season, season_ref


def _open_members(db, team_id, season_id):
    return db.scalars(
        select(TeamMembership).where(
            TeamMembership.team_id == team_id,
            TeamMembership.season_id == season_id,
            TeamMembership.left_on.is_(None),
        )
    ).all()


def plan(db, rows, ctx: ImportContext, res: Resolver) -> list[RowResult]:
    out: list[RowResult] = []
    state = {
        "triples": {},  # (player, team, season_key) -> row_no
        "open": {},  # (player, season_key) -> (team_id, row_no) for open stints planned in this file
        "jerseys": {},  # (team, season_key) -> {jersey_no}
        "captain": {},  # (team, season_key) -> row_no
        "vice": {},
    }
    for row_no, row in rows:
        r = RowResult(row_no, row)
        out.append(r)
        try:
            _plan_row(db, r, row, ctx, res, state)
        except RowError as e:
            r.fail(str(e))
    return out


def _plan_row(db, r, row, ctx, res, st):
    p_ext, p_name = norm(row.get("player_id")), norm(row.get("player_name"))
    t_ext, t_name = norm(row.get("team_id")), norm(row.get("team_name"))
    r.label = f"{p_name or p_ext} -> {t_name or t_ext}"
    player = res.find_player(p_ext, p_name)
    if player is None:
        raise RowError(f"Unknown player '{p_name or p_ext}'. Import the players first.")
    team = res.find_team(t_ext, t_name)
    if team is None:
        raise RowError(f"Unknown team '{t_name or t_ext}'. Import the teams first.")
    season_name, season, year = season_ref(row, ctx, res)
    skey = season_name.lower()
    r.label = f"{player.full_name} -> {team.name} ({season_name})"

    jersey = parse_int(row.get("jersey_no"), "jersey_no", 0, 999)
    is_cap = bool(parse_bool(row.get("is_captain"), "is_captain"))
    is_vice = bool(parse_bool(row.get("is_vice_captain"), "is_vice_captain"))
    joined = parse_date_text(row.get("joined_on"), "joined_on")
    left = parse_date_text(row.get("left_on"), "left_on")
    if joined is None:
        joined = (season.start_date if season and season.start_date else date(year, 1, 1))
    if left and left < joined:
        raise RowError(f"left_on ({left}) is before joined_on ({joined}).")

    triple = (player.id, team.id, skey)
    if triple in st["triples"]:
        raise RowError(f"Same player, team and season as row {st['triples'][triple]} in this file.")
    existing = None
    if season is not None:
        existing = db.scalar(select(TeamMembership).where(
            TeamMembership.player_id == player.id, TeamMembership.team_id == team.id,
            TeamMembership.season_id == season.id))
        if existing is None and left is None:
            other = db.scalar(select(TeamMembership).where(
                TeamMembership.player_id == player.id, TeamMembership.season_id == season.id,
                TeamMembership.left_on.is_(None)))
            if other is not None:
                other_team = res.teams.get(other.team_id)
                raise RowError(
                    f"{player.full_name} is already in '{other_team.name if other_team else other.team_id}' for "
                    f"{season_name}. To record a move, give the old stint a left_on date."
                )
    if left is None:
        planned = st["open"].get((player.id, skey))
        if planned and planned[0] != team.id:
            raise RowError(f"{player.full_name} already has an open stint in another team in row {planned[1]}.")
    st["triples"][triple] = r.row_no
    if left is None:
        st["open"][(player.id, skey)] = (team.id, r.row_no)

    if existing is not None:  # already imported: nothing to do (only fill a missing jersey number)
        if jersey is not None and existing.jersey_no is None and _jersey_free(db, st, team.id, season, skey, jersey, existing.id):
            r.action = "update"
            r.payload = {"membership_id": existing.id, "jersey_no": jersey}
            st["jerseys"].setdefault((team.id, skey), set()).add(jersey)
        return

    # jersey / captain checks apply to open stints only
    if left is None:
        if jersey is not None and not _jersey_free(db, st, team.id, season, skey, jersey, None):
            r.warn(f"Jersey {jersey} is already taken in {team.name} for {season_name}; left blank.")
            jersey = None
        if jersey is not None:
            st["jerseys"].setdefault((team.id, skey), set()).add(jersey)
        if is_cap and _flag_taken(db, st, "captain", team.id, season, skey):
            r.warn(f"{team.name} already has a captain for {season_name}; captain flag ignored.")
            is_cap = False
        if is_vice and _flag_taken(db, st, "vice", team.id, season, skey):
            r.warn(f"{team.name} already has a vice-captain for {season_name}; vice-captain flag ignored.")
            is_vice = False
        if is_cap:
            st["captain"][(team.id, skey)] = r.row_no
        if is_vice:
            st["vice"][(team.id, skey)] = r.row_no
    else:
        jersey = jersey  # closed stints keep their jersey number as history

    r.action = "create"
    r.payload = {
        "player_id": player.id, "team_id": team.id, "season_name": season_name, "jersey_no": jersey,
        "is_captain": is_cap, "is_vice_captain": is_vice, "joined_on": joined, "left_on": left,
    }


def _jersey_free(db, st, team_id, season, skey, jersey, exclude_id) -> bool:
    if jersey in st["jerseys"].get((team_id, skey), set()):
        return False
    if season is not None:
        for m in _open_members(db, team_id, season.id):
            if m.jersey_no == jersey and m.id != exclude_id:
                return False
    return True


def _flag_taken(db, st, flag, team_id, season, skey) -> bool:
    if (team_id, skey) in st[flag]:
        return True
    if season is not None:
        attr = "is_captain" if flag == "captain" else "is_vice_captain"
        return any(getattr(m, attr) for m in _open_members(db, team_id, season.id))
    return False


def apply(db, results, ctx: ImportContext) -> None:
    user = audit_user(ctx)
    for r in results:
        if not r.will_save:
            continue
        p = r.payload
        if r.action == "create":
            season = ensure_season(db, p["season_name"], ctx)
            m = TeamMembership(
                player_id=p["player_id"], team_id=p["team_id"], season_id=season.id,
                jersey_no=p["jersey_no"], is_captain=p["is_captain"], is_vice_captain=p["is_vice_captain"],
                joined_on=p["joined_on"], left_on=p["left_on"],
            )
            db.add(m)
            db.flush()
            audit.log(db, "membership", m.id, "import_create", None, audit.snapshot(m), user)
        else:
            m = db.get(TeamMembership, p["membership_id"])
            old = audit.snapshot(m)
            m.jersey_no = p["jersey_no"]
            db.flush()
            audit.log(db, "membership", m.id, "import_update", old, audit.snapshot(m), user)