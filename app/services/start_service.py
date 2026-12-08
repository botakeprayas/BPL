"""Match start flow: playing XI -> toss (creates innings 1) -> openers + opening bowler -> live.

Everything here is audit logged. Rules come from the match's RuleSet (players_per_team)."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.models import Ball, Innings, Match, MatchPlayer, Player, RuleSet, Team, TeamMembership
from app.services import audit, player_service
from app.services.common import norm
from app.services.errors import ValidationError
from app.services.match_status import ensure_transition

EDITABLE_STATUSES = ("scheduled", "toss")


@dataclass
class Candidate:
    """One row in a team's pick list."""
    player: Player
    jersey_no: int | None
    is_captain: bool
    is_vice_captain: bool
    substitute: bool  # not in the season squad (added at the last minute)
    selected: bool  # currently in the playing XI


# ------------------------------------------------------------------ helpers
def get_match(db, match_id: int) -> Match:
    m = db.get(Match, match_id)
    if not m:
        raise ValidationError("Match not found.")
    return m


def team_ids(m: Match) -> tuple[int, int]:
    return m.team_a_id, m.team_b_id


def required_players(db, m: Match) -> int:
    return db.get(RuleSet, m.ruleset_id).players_per_team


def _team_name(db, team_id: int) -> str:
    return db.get(Team, team_id).name


def _check_team(m: Match, team_id: int) -> None:
    if team_id not in team_ids(m):
        raise ValidationError("That team is not playing in this match.")


def _squad_members(db, m: Match, team_id: int) -> list[TeamMembership]:
    rows = db.scalars(
        select(TeamMembership)
        .where(TeamMembership.team_id == team_id, TeamMembership.season_id == m.season_id,
               TeamMembership.left_on.is_(None))
        .options(joinedload(TeamMembership.player))
    ).all()
    rows = [r for r in rows if r.player.is_active]
    return sorted(rows, key=lambda r: (r.jersey_no is None, r.jersey_no or 0, r.player.first_name))


def team_pool(db, m: Match, team_id: int) -> list[Candidate]:
    """Season squad of the team plus anyone added for this match, with their current selection."""
    rows = {r.player_id: r for r in db.scalars(
        select(MatchPlayer).where(MatchPlayer.match_id == m.id, MatchPlayer.team_id == team_id))}
    pool, member_ids = [], set()
    for ms in _squad_members(db, m, team_id):
        member_ids.add(ms.player_id)
        row = rows.get(ms.player_id)
        pool.append(Candidate(ms.player, ms.jersey_no, ms.is_captain, ms.is_vice_captain, False,
                              bool(row and row.is_playing)))
    for pid, row in rows.items():
        if pid not in member_ids:
            pool.append(Candidate(db.get(Player, pid), None, False, False, True, row.is_playing))
    return pool


def playing_ids(db, match_id: int, team_id: int) -> list[int]:
    return list(db.scalars(
        select(MatchPlayer.player_id)
        .where(MatchPlayer.match_id == match_id, MatchPlayer.team_id == team_id, MatchPlayer.is_playing.is_(True))
        .order_by(MatchPlayer.batting_order, MatchPlayer.id)))


def playing_players(db, match_id: int, team_id: int) -> list[Player]:
    return [db.get(Player, pid) for pid in playing_ids(db, match_id, team_id)]


def add_options(db, m: Match, team_id: int) -> list[Player]:
    """Active players who can still be added to this team for this match."""
    in_pool = {c.player.id for c in team_pool(db, m, team_id)}
    other = next(t for t in team_ids(m) if t != team_id)
    other_playing = set(playing_ids(db, m.id, other))
    return [p for p in db.scalars(select(Player).where(Player.is_active.is_(True))
                                  .order_by(Player.first_name, Player.last_name))
            if p.id not in in_pool and p.id not in other_playing]


def xi_complete(db, m: Match) -> bool:
    need = required_players(db, m)
    return all(len(playing_ids(db, m.id, t)) == need for t in team_ids(m))


def _ensure_xi_complete(db, m: Match) -> None:
    need = required_players(db, m)
    for t in team_ids(m):
        n = len(playing_ids(db, m.id, t))
        if n != need:
            raise ValidationError(
                f"Cannot start the match: {_team_name(db, t)} has {n} players selected "
                f"but the rule set needs {need}."
            )


def wizard_step(db, m: Match) -> str:
    """Where the person should be: squads | toss | openers | score | closed."""
    if m.status == "scheduled":
        return "toss" if xi_complete(db, m) else "squads"
    if m.status == "toss":
        return "openers"
    if m.status in ("live", "innings_break"):
        return "score"
    return "closed"


def first_innings(db, match_id: int) -> Innings | None:
    return db.scalar(select(Innings).where(
        Innings.match_id == match_id, Innings.innings_no == 1, Innings.is_super_over.is_(False)))


# ------------------------------------------------------------------ step 1: playing XI
def _apply_xi(db, m: Match, team_id: int, ids: list[int]) -> None:
    member_ids = {x.player_id for x in _squad_members(db, m, team_id)}
    rows = {r.player_id: r for r in db.scalars(
        select(MatchPlayer).where(MatchPlayer.match_id == m.id, MatchPlayer.team_id == team_id))}
    for order, pid in enumerate(ids, start=1):
        row = rows.get(pid)
        if row is None:
            row = MatchPlayer(match_id=m.id, team_id=team_id, player_id=pid, is_substitute=pid not in member_ids)
            db.add(row)
        row.is_playing, row.batting_order = True, order
    for pid, row in rows.items():
        if pid not in ids:
            row.is_playing, row.batting_order = False, None


def save_playing_xis(db, match_id: int, selections: dict[int, list[int]], user: str = "admin") -> None:
    """Saves both teams' XI together: either both are valid and saved, or nothing changes."""
    m = get_match(db, match_id)
    if m.status not in EDITABLE_STATUSES:
        raise ValidationError("The playing XI can only be changed before the match starts.")
    need = required_players(db, m)
    clean: dict[int, list[int]] = {}
    for tid in team_ids(m):
        ids = list(dict.fromkeys(selections.get(tid, [])))
        if len(ids) != need:
            raise ValidationError(f"{_team_name(db, tid)}: select exactly {need} players (you selected {len(ids)}).")
        pool = {c.player.id for c in team_pool(db, m, tid)}
        if any(pid not in pool for pid in ids):
            raise ValidationError("A selected player is not in this team's list. Add them as a last-minute player first.")
        clean[tid] = ids
    a, b = team_ids(m)
    both = set(clean[a]) & set(clean[b])
    if both:
        raise ValidationError(f"{db.get(Player, next(iter(both))).full_name} is selected for both teams.")
    old = {str(t): playing_ids(db, m.id, t) for t in (a, b)}
    for tid in (a, b):
        _apply_xi(db, m, tid, clean[tid])
    db.flush()
    audit.log(db, "match", m.id, "playing_xi", {"playing": old},
              {"playing": {str(t): clean[t] for t in (a, b)}}, user)
    db.commit()


def add_last_minute_player(db, match_id: int, team_id: int, player_id: int | None = None,
                           new_player: dict | None = None, force: bool = False, user: str = "admin") -> Player:
    """Adds someone outside the season squad to this team's list for this match (not yet in the XI).
    Either an existing active player, or a brand-new player created inline."""
    m = get_match(db, match_id)
    if m.status not in EDITABLE_STATUSES:
        raise ValidationError("Players can only be added before the match starts.")
    _check_team(m, team_id)
    created = False
    if player_id:
        player = db.get(Player, player_id)
        if not player:
            raise ValidationError("Player not found.")
        if not player.is_active:
            raise ValidationError(f"{player.full_name} is inactive.")
    elif new_player and norm(new_player.get("first_name")):
        player = player_service.create_player(db, new_player, force=force, user=user)  # may raise DuplicateWarning
        created = True
    else:
        raise ValidationError("Choose a player, or type a name to create a new one.")
    if player.id in {x.player_id for x in _squad_members(db, m, team_id)}:
        raise ValidationError(f"{player.full_name} is already in the {_team_name(db, team_id)} squad list.")
    row = db.scalar(select(MatchPlayer).where(MatchPlayer.match_id == m.id, MatchPlayer.player_id == player.id))
    if row is not None:
        if row.team_id == team_id:
            raise ValidationError(f"{player.full_name} is already in this team's list.")
        if row.is_playing:
            raise ValidationError(f"{player.full_name} is already in the other team's playing XI.")
        db.delete(row)
        db.flush()
    db.add(MatchPlayer(match_id=m.id, team_id=team_id, player_id=player.id, is_substitute=True, is_playing=False))
    db.flush()
    audit.log(db, "match", m.id, "add_last_minute_player", None,
              {"team_id": team_id, "player_id": player.id, "name": player.full_name, "new_player": created}, user)
    db.commit()
    return player


# ------------------------------------------------------------------ step 2: toss
def record_toss(db, match_id: int, winner_team_id: int, decision: str, user: str = "admin") -> Innings:
    """Records the toss (status scheduled -> toss) and creates innings 1. Can be corrected until play starts."""
    m = get_match(db, match_id)
    if m.status not in EDITABLE_STATUSES:
        raise ValidationError("The toss can only be recorded before the match starts.")
    if winner_team_id not in team_ids(m):
        raise ValidationError("Choose which team won the toss.")
    if decision not in ("bat", "field"):
        raise ValidationError("Choose whether the toss winner bats or bowls first.")
    _ensure_xi_complete(db, m)
    other = next(t for t in team_ids(m) if t != winner_team_id)
    batting, bowling = (winner_team_id, other) if decision == "bat" else (other, winner_team_id)
    old = audit.snapshot(m)
    if m.status == "scheduled":
        ensure_transition(m.status, "toss")
    m.status, m.toss_winner_id, m.toss_decision = "toss", winner_team_id, decision
    inn = first_innings(db, m.id)
    if inn is None:
        inn = Innings(match_id=m.id, innings_no=1, batting_team_id=batting, bowling_team_id=bowling,
                      status="not_started", is_super_over=False)
        db.add(inn)
    else:  # toss corrected before play
        inn.batting_team_id, inn.bowling_team_id = batting, bowling
        inn.opening_striker_id = inn.opening_non_striker_id = inn.opening_bowler_id = None
    db.flush()
    audit.log(db, "match", m.id, "toss", old, audit.snapshot(m), user)
    db.commit()
    return inn


# ------------------------------------------------------------------ step 3: openers -> live
def start_play(db, match_id: int, striker_id: int, non_striker_id: int, bowler_id: int,
               user: str = "admin") -> Innings:
    """Saves openers and the opening bowler, then status toss -> live."""
    m = get_match(db, match_id)
    if m.status != "toss":
        ensure_transition(m.status, "live")  # raises for scheduled/completed/...
        raise ValidationError("This match has already started.")
    inn = first_innings(db, m.id)
    if inn is None:
        raise ValidationError("Record the toss first.")
    _ensure_xi_complete(db, m)
    if striker_id == non_striker_id:
        raise ValidationError("The striker and non-striker must be two different players.")
    batting = set(playing_ids(db, m.id, inn.batting_team_id))
    bowling = set(playing_ids(db, m.id, inn.bowling_team_id))
    if striker_id not in batting or non_striker_id not in batting:
        raise ValidationError("Both openers must be from the batting team's playing XI.")
    if bowler_id not in bowling:
        raise ValidationError("The opening bowler must be from the bowling team's playing XI.")
    old = audit.snapshot(m)
    ensure_transition(m.status, "live")
    m.status = "live"
    inn.opening_striker_id, inn.opening_non_striker_id, inn.opening_bowler_id = striker_id, non_striker_id, bowler_id
    inn.status = "in_progress"
    db.flush()
    audit.log(db, "match", m.id, "start", old,
              {**audit.snapshot(m), "striker_id": striker_id, "non_striker_id": non_striker_id, "bowler_id": bowler_id}, user)
    db.commit()
    return inn


# ------------------------------------------------------------------ scoring screen data
def innings_score(db, innings_id: int) -> dict:
    """Runs, wickets and overs DERIVED from the non-deleted balls of an innings."""
    rows = db.execute(select(Ball.runs_off_bat, Ball.extra_runs, Ball.is_wicket, Ball.legal_ball_flag)
                      .where(Ball.innings_id == innings_id, Ball.is_deleted.is_(False))).all()
    legal = sum(1 for _, _, _, is_legal in rows if is_legal)
    return {"runs": sum(r + e for r, e, _, _ in rows), "wickets": sum(1 for _, _, w, _ in rows if w),
            "balls": legal, "overs": f"{legal // 6}.{legal % 6}"}