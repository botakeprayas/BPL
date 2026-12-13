"""Derived season standings, leaderboards and team summaries.

All totals come from Match, Innings and Ball rows (plus imported historical totals where
there is no live data). Results are recomputed rather than stored as edited totals.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import cmp_to_key
import threading
import time

from sqlalchemy import func, select

from app.models import (
    Ball,
    HistoricalMatchSummary,
    HistoricalPlayerStat,
    Innings,
    Match,
    MatchPlayer,
    Player,
    RuleSet,
    Season,
    Team,
    TeamMembership,
)
from app.services import career_stats, scoring_service


@dataclass
class TeamStanding:
    team_id: int
    name: str
    played: int = 0
    won: int = 0
    lost: int = 0
    tied: int = 0
    no_result: int = 0
    points: int = 0
    runs_for: int = 0
    balls_faced: int = 0
    runs_against: int = 0
    balls_bowled: int = 0

    @property
    def overs_faced(self) -> float:
        return self.balls_faced / 6

    @property
    def overs_bowled(self) -> float:
        return self.balls_bowled / 6

    @property
    def nrr(self) -> float:
        for_overs = self.overs_faced
        against_overs = self.overs_bowled
        for_rate = self.runs_for / for_overs if for_overs else 0.0
        against_rate = self.runs_against / against_overs if against_overs else 0.0
        return round(for_rate - against_rate, 3)


_cache: dict[tuple, tuple[float, object]] = {}
_cache_lock = threading.Lock()


def _cache_get(key: tuple, ttl: float = 10.0):
    now = time.monotonic()
    with _cache_lock:
        found = _cache.get(key)
        if found and now - found[0] < ttl:
            return found[1]
    return None


def _cache_put(key: tuple, value: object) -> object:
    with _cache_lock:
        _cache[key] = (time.monotonic(), value)
    return value


def _cache_version(db, season_id: int) -> str:
    match_row = db.execute(
        select(
            func.count(Match.id),
            func.coalesce(func.sum(func.length(func.coalesce(Match.status, ""))), 0),
            func.coalesce(func.sum(func.length(func.coalesce(Match.result_type, ""))), 0),
        ).where(Match.season_id == season_id)
    ).one()
    ball_row = db.execute(
        select(
            func.count(Ball.id),
            func.coalesce(func.sum(Ball.runs_off_bat), 0),
            func.coalesce(func.sum(Ball.extra_runs), 0),
        )
        .join(Innings, Ball.innings_id == Innings.id)
        .join(Match, Innings.match_id == Match.id)
        .where(Match.season_id == season_id)
    ).one()
    hist_matches = db.scalar(
        select(func.count(HistoricalMatchSummary.id)).where(
            HistoricalMatchSummary.season_id == season_id
        )
    ) or 0
    hist_stats = db.scalar(
        select(func.count(HistoricalPlayerStat.id)).where(HistoricalPlayerStat.season_id == season_id)
    ) or 0
    return ".".join(str(x) for x in (*match_row, *ball_row, hist_matches, hist_stats))


def _team_names(db, team_ids) -> dict[int, str]:
    return {
        team.id: team.name
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids)))
    }


def calculate_nrr(runs_for: int, balls_faced: int, runs_against: int, balls_bowled: int) -> float:
    """Net run rate: runs/overs for minus runs/overs against."""
    for_overs = balls_faced / 6
    against_overs = balls_bowled / 6
    for_rate = runs_for / for_overs if for_overs else 0.0
    against_rate = runs_against / against_overs if against_overs else 0.0
    return round(for_rate - against_rate, 3)


def points_table(db, season_id: int) -> dict:
    """Return points table, tie-breaker description and head-to-head records."""
    key = ("points", season_id, _cache_version(db, season_id))
    cached = _cache_get(key)
    if cached is not None:
        return cached

    season = db.get(Season, season_id)
    if not season:
        return {"season": None, "rows": [], "tie_breakers": []}

    matches = db.scalars(
        select(Match).where(
            Match.season_id == season_id,
            Match.status.in_(("completed", "abandoned")),
        )
    ).all()

    team_ids = {team_id for m in matches for team_id in (m.team_a_id, m.team_b_id)}
    names = _team_names(db, team_ids)
    standings = {tid: TeamStanding(tid, names.get(tid, f"Team #{tid}")) for tid in team_ids}
    head_to_head: dict[tuple[int, int], dict[str, int]] = {}

    def h2h(a: int, b: int) -> dict[str, int]:
        key = (a, b) if a < b else (b, a)
        return head_to_head.setdefault(key, {"a": a, "b": b, "played": 0, "a_wins": 0, "b_wins": 0})

    for m in matches:
        a, b = m.team_a_id, m.team_b_id
        ra = standings[a]
        rb = standings[b]
        rs = db.get(RuleSet, m.ruleset_id)
        p_win = rs.points_win if rs else 2
        p_tie = rs.points_tie if rs else 1
        p_nr = rs.points_noresult if rs else 1

        rec = h2h(a, b)
        rec["played"] += 1
        if m.status == "abandoned" or m.result_type in ("no_result", "abandoned"):
            ra.played += 1
            rb.played += 1
            ra.no_result += 1
            rb.no_result += 1
            ra.points += p_nr
            rb.points += p_nr
        elif m.result_type == "tie" or m.winner_id is None:
            ra.played += 1
            rb.played += 1
            ra.tied += 1
            rb.tied += 1
            ra.points += p_tie
            rb.points += p_tie
        elif m.winner_id in (a, b):
            winner, loser = (ra, rb) if m.winner_id == a else (rb, ra)
            winner.played += 1
            loser.played += 1
            winner.won += 1
            loser.lost += 1
            winner.points += p_win
            if rec["a"] == a:
                (rec.__setitem__("a_wins", rec["a_wins"] + 1)
                 if m.winner_id == a else rec.__setitem__("b_wins", rec["b_wins"] + 1))
            else:
                (rec.__setitem__("b_wins", rec["b_wins"] + 1)
                 if m.winner_id == a else rec.__setitem__("a_wins", rec["a_wins"] + 1))

        if m.status == "completed":
            try:
                ctx = scoring_service.load(db, m.id)
            except Exception:
                ctx = None
            if ctx:
                for state in ctx.states:
                    if state.info.is_super_over:
                        continue
                    batting = standings[state.info.batting_team_id]
                    bowling = standings[state.info.bowling_team_id]
                    full_overs = state.total_overs * 6
                    faced_balls = full_overs if state.end_reason == "all_out" else state.legal_balls
                    batting.runs_for += state.runs
                    batting.balls_faced += faced_balls
                    bowling.runs_against += state.runs
                    bowling.balls_bowled += faced_balls

    allowed = ("nrr", "head_to_head", "wins")
    configured = [v.strip() for v in (season.tie_breaker_order or "").split(",") if v.strip()]
    configured = [v for v in configured if v in allowed]
    configured = configured or ["nrr", "head_to_head", "wins"]

    def h2h_wins(team_id: int, tied_ids: set[int]) -> int:
        total = 0
        for rec in head_to_head.values():
            other = rec["b"] if team_id == rec["a"] else rec["a"] if team_id == rec["b"] else None
            if other not in tied_ids:
                continue
            if team_id == rec["a"]:
                total += rec["a_wins"]
            else:
                total += rec["b_wins"]
        return total

    rows = list(standings.values())

    def compare(a: TeamStanding, b: TeamStanding) -> int:
        if a.points != b.points:
            return -1 if a.points > b.points else 1
        tied_ids = {r.team_id for r in rows if r.points == a.points}
        for method in configured:
            if method == "nrr" and a.nrr != b.nrr:
                return -1 if a.nrr > b.nrr else 1
            if method == "head_to_head" and h2h_wins(a.team_id, tied_ids) != h2h_wins(b.team_id, tied_ids):
                return -1 if h2h_wins(a.team_id, tied_ids) > h2h_wins(b.team_id, tied_ids) else 1
            if method == "wins" and a.won != b.won:
                return -1 if a.won > b.won else 1
        a_name, b_name = (a.name or "").lower(), (b.name or "").lower()
        if a_name != b_name:
            return -1 if a_name < b_name else 1
        return 0

    rows.sort(key=cmp_to_key(compare))
    result = {"season": season, "rows": rows, "tie_breakers": configured}
    return _cache_put(key, result)


def leaderboards(db, season_id: int, min_balls: int = 10, min_overs: float = 1.0) -> dict:
    key = ("leaderboards", season_id, min_balls, min_overs, _cache_version(db, season_id))
    cached = _cache_get(key)
    if cached is not None:
        return cached
    season = db.get(Season, season_id)
    if not season:
        return {"season": None, "orange": [], "purple": [], "sixes": [], "fours": [],
                "strike": [], "economy": [], "figures": [], "highest": [], "mvp": []}

    stats = []
    for player in db.scalars(select(Player)):
        season_line, overall = career_stats.career_summary(db, player.id)
        line = next((l for l in season_line if l.label == season.name), None)
        if line:
            stats.append({"player": player, "stats": line})

    def rank(field: str, reverse: bool = True):
        return sorted(
            stats,
            key=lambda item: (
                getattr(item["stats"], field) if getattr(item["stats"], field) is not None else -1,
                item["player"].full_name,
            ),
            reverse=reverse,
        )

    orange = rank("runs")[:10]
    purple = rank("wickets")[:10]
    sixes = rank("sixes")[:10]
    fours = rank("fours")[:10]
    highest = rank("highest_score")[:10]
    strike = [x for x in stats if x["stats"].balls >= min_balls]
    strike.sort(key=lambda x: (-(x["stats"].strike_rate or 0), x["player"].full_name))
    economy = [x for x in stats if x["stats"].balls_bowled >= min_overs * 6]
    economy.sort(key=lambda x: ((x["stats"].economy if x["stats"].economy is not None else 999999),
                                x["player"].full_name))

    figures = []
    for item in stats:
        line = item["stats"]
        if line.wickets or line.balls_bowled:
            figures.append({
                "player": item["player"],
                "wickets": line.wickets,
                "runs": line.runs_conceded,
                "overs": line.overs,
            })
    figures.sort(key=lambda x: (-x["wickets"], x["runs"], x["player"].full_name))

    first_rules = db.scalars(
        select(RuleSet)
        .join(Match, Match.ruleset_id == RuleSet.id)
        .where(Match.season_id == season_id)
        .order_by(Match.id)
    ).first()
    weights = first_rules or RuleSet(
        name="", overs_per_innings=1, players_per_team=2, max_overs_per_bowler=None,
        wide_runs=1, noball_runs=1, free_hit_on_noball=False, wide_rebowl=True,
        last_man_batting_allowed=False, super_over_enabled=False, powerplay_overs=0,
        points_win=2, points_tie=1, points_noresult=1,
    )

    matches = db.scalars(select(Match).where(Match.season_id == season_id)).all()
    pom_counts = {}
    for m in matches:
        if m.player_of_match_id:
            pom_counts[m.player_of_match_id] = pom_counts.get(m.player_of_match_id, 0) + 1

    mvp = []
    for item in stats:
        player = item["player"]
        line = item["stats"]
        points = (
            line.runs * weights.mvp_run_points
            + line.wickets * weights.mvp_wicket_points
            + line.fours * weights.mvp_four_points
            + line.sixes * weights.mvp_six_points
            + pom_counts.get(player.id, 0) * weights.mvp_pom_points
        )
        mvp.append({"player": player, "points": points})
    mvp.sort(key=lambda x: (-x["points"], x["player"].full_name))

    result = {
        "season": season,
        "orange": orange,
        "purple": purple,
        "sixes": sixes,
        "fours": fours,
        "strike": strike[:10],
        "economy": economy[:10],
        "figures": figures[:10],
        "highest": highest,
        "mvp": mvp[:10],
        "min_balls": min_balls,
        "min_overs": min_overs,
    }
    return _cache_put(key, result)


def team_page(db, team_id: int, season_id: int) -> dict:
    key = ("team", team_id, season_id, _cache_version(db, season_id))
    cached = _cache_get(key)
    if cached is not None:
        return cached
    team = db.get(Team, team_id)
    season = db.get(Season, season_id)
    if not team or not season:
        return {"team": None, "season": None, "squad": [], "results": [], "head_to_head": []}

    active, past = [], []
    memberships = db.scalars(
        select(TeamMembership).where(
            TeamMembership.team_id == team_id,
            TeamMembership.season_id == season_id,
        )
    ).all()
    for membership in memberships:
        (active if membership.left_on is None else past).append(membership)

    matches = db.scalars(
        select(Match).where(
            Match.season_id == season_id,
            (Match.team_a_id == team_id) | (Match.team_b_id == team_id),
        ).order_by(Match.scheduled_at, Match.id)
    ).all()
    teams = {t.id: t.name for t in db.scalars(select(Team))}
    results = []
    h2h = {}
    for m in matches:
        opponent_id = m.team_b_id if m.team_a_id == team_id else m.team_a_id
        rec = h2h.setdefault(opponent_id, {"team_id": opponent_id, "name": teams.get(opponent_id, "?"),
                                           "played": 0, "won": 0, "lost": 0, "tied": 0, "no_result": 0})
        if m.status in ("completed", "abandoned"):
            rec["played"] += 1
            if m.status == "abandoned" or m.result_type in ("no_result", "abandoned"):
                rec["no_result"] += 1
            elif m.result_type == "tie" or m.winner_id is None:
                rec["tied"] += 1
            elif m.winner_id == team_id:
                rec["won"] += 1
            else:
                rec["lost"] += 1
        results.append({
            "match": m,
            "opponent": teams.get(opponent_id, "?"),
            "status": m.status,
            "margin": m.margin_text,
        })

    historical = db.scalars(
        select(HistoricalMatchSummary).where(
            HistoricalMatchSummary.season_id == season_id,
            (HistoricalMatchSummary.team_a_id == team_id) | (HistoricalMatchSummary.team_b_id == team_id),
        ).order_by(HistoricalMatchSummary.match_date.desc())
    ).all()
    for h in historical:
        opponent_id = h.team_b_id if h.team_a_id == team_id else h.team_a_id
        rec = h2h.setdefault(opponent_id, {"team_id": opponent_id, "name": teams.get(opponent_id, "?"),
                                           "played": 0, "won": 0, "lost": 0, "tied": 0, "no_result": 0})
        rec["played"] += 1
        if h.result_type in ("no_result", "abandoned"):
            rec["no_result"] += 1
        elif h.result_type == "tie" or h.winner_id is None:
            rec["tied"] += 1
        elif h.winner_id == team_id:
            rec["won"] += 1
        else:
            rec["lost"] += 1
        results.append({
            "match": h,
            "opponent": teams.get(opponent_id, "?"),
            "status": "completed",
            "margin": h.margin_text,
            "historical": True,
        })

    result = {
        "team": team,
        "season": season,
        "squad": active,
        "past_squad": past,
        "results": results,
        "head_to_head": sorted(h2h.values(), key=lambda x: x["name"]),
    }
    return _cache_put(key, result)
