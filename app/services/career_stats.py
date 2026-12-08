"""Career numbers for one player: OLD imported totals (historical_player_stats) combined with
LIVE numbers derived from ball events. Rule 1 holds: live numbers are always computed from balls."""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import or_, select

from app.models import Ball, HistoricalPlayerStat, Innings, Match, MatchPlayer, Season

# Dismissals credited to the bowler (run outs, retirements etc. are not).
BOWLER_WICKETS = {"bowled", "caught", "lbw", "stumped", "hit_wicket"}

_SUM_FIELDS = (
    "matches", "batting_innings", "not_outs", "runs", "balls", "fours", "sixes",
    "bowling_innings", "balls_bowled", "runs_conceded", "wickets", "maidens",
)


@dataclass
class StatLine:
    label: str  # season name, or "Career"
    year: int = 0
    sources: set = field(default_factory=set)  # {"historical", "live"}
    matches: int = 0
    batting_innings: int = 0
    not_outs: int = 0
    runs: int = 0
    balls: int = 0
    highest_score: int = 0
    fours: int = 0
    sixes: int = 0
    bowling_innings: int = 0
    balls_bowled: int = 0
    runs_conceded: int = 0
    wickets: int = 0
    maidens: int = 0

    @property
    def source_label(self) -> str:
        return " + ".join(sorted(self.sources)) if self.sources else ""

    @property
    def strike_rate(self):
        return round(self.runs * 100 / self.balls, 1) if self.balls else None

    @property
    def average(self):
        outs = self.batting_innings - self.not_outs
        return round(self.runs / outs, 1) if outs > 0 else None

    @property
    def overs(self) -> str:
        return f"{self.balls_bowled // 6}.{self.balls_bowled % 6}"

    @property
    def economy(self):
        return round(self.runs_conceded * 6 / self.balls_bowled, 2) if self.balls_bowled else None

    @property
    def bowling_average(self):
        return round(self.runs_conceded / self.wickets, 1) if self.wickets else None

    @property
    def has_batting(self) -> bool:
        return self.batting_innings > 0 or self.balls > 0 or self.runs > 0

    @property
    def has_bowling(self) -> bool:
        return self.balls_bowled > 0 or self.wickets > 0 or self.bowling_innings > 0


def _live_lines(db, player_id: int) -> dict[int, StatLine]:
    """Per season, from non-deleted ball events."""
    rows = db.execute(
        select(Ball, Match.season_id, Innings.match_id)
        .join(Innings, Ball.innings_id == Innings.id)
        .join(Match, Innings.match_id == Match.id)
        .where(
            Ball.is_deleted.is_(False),
            or_(Ball.striker_id == player_id, Ball.bowler_id == player_id, Ball.player_out_id == player_id),
        )
    ).all()
    lines: dict[int, StatLine] = {}
    match_ids: dict[int, set] = {}
    bat_runs: dict[tuple, int] = {}  # (season, innings) -> runs scored by the player
    dismissed: set = set()
    bowled_in: set = set()

    for ball, season_id, match_id in rows:
        line = lines.setdefault(season_id, StatLine(label="", sources={"live"}))
        match_ids.setdefault(season_id, set()).add(match_id)
        key = (season_id, ball.innings_id)
        dead = ball.extra_type == "penalty" or ball.wicket_type in ("retired_hurt", "retired_out", "timed_out")
        if ball.striker_id == player_id and not dead:
            bat_runs[key] = bat_runs.get(key, 0) + ball.runs_off_bat
            line.runs += ball.runs_off_bat
            if ball.extra_type != "wide":  # a wide is not a ball faced
                line.balls += 1
            if ball.runs_off_bat == 4:  # NOTE: no is_boundary flag exists yet, so 4 runs = a four
                line.fours += 1
            elif ball.runs_off_bat == 6:
                line.sixes += 1
        if ball.player_out_id == player_id:
            bat_runs.setdefault(key, 0)  # out at the non-striker's end still counts as an innings
            if ball.wicket_type != "retired_hurt":  # retired hurt: not out
                dismissed.add(key)
        if ball.bowler_id == player_id and not dead:
            bowled_in.add(key)
            if ball.legal_ball_flag:
                line.balls_bowled += 1
            line.runs_conceded += ball.runs_off_bat + (ball.extra_runs if ball.extra_type in ("wide", "noball") else 0)
            if ball.is_wicket and ball.wicket_type in BOWLER_WICKETS:
                line.wickets += 1

    for (season_id, _inn), runs in bat_runs.items():
        line = lines[season_id]
        line.batting_innings += 1
        line.highest_score = max(line.highest_score, runs)
        if (season_id, _inn) not in dismissed:
            line.not_outs += 1
    for season_id, _inn in bowled_in:
        lines[season_id].bowling_innings += 1

    # matches played: squad entries (is_playing) plus any match the player appears in a ball
    squad = db.execute(
        select(Match.season_id, MatchPlayer.match_id)
        .join(Match, MatchPlayer.match_id == Match.id)
        .where(MatchPlayer.player_id == player_id, MatchPlayer.is_playing.is_(True))
    ).all()
    for season_id, match_id in squad:
        match_ids.setdefault(season_id, set()).add(match_id)
        lines.setdefault(season_id, StatLine(label="", sources={"live"}))
    for season_id, ids in match_ids.items():
        lines[season_id].matches = len(ids)
    return lines


def career_summary(db, player_id: int) -> tuple[list[StatLine], StatLine]:
    """Returns (one line per season, newest first; totals line)."""
    seasons = {s.id: s for s in db.scalars(select(Season))}
    lines: dict[int, StatLine] = {}

    for h in db.scalars(select(HistoricalPlayerStat).where(HistoricalPlayerStat.player_id == player_id)):
        line = StatLine(label="", sources={"historical"})
        for f in _SUM_FIELDS:
            setattr(line, f, getattr(h, f))
        line.highest_score = h.highest_score
        lines[h.season_id] = line

    for season_id, live in _live_lines(db, player_id).items():
        if season_id in lines:  # same season has both old totals and live balls: add them up
            line = lines[season_id]
            for f in _SUM_FIELDS:
                setattr(line, f, getattr(line, f) + getattr(live, f))
            line.highest_score = max(line.highest_score, live.highest_score)
            line.sources |= live.sources
        else:
            lines[season_id] = live

    for season_id, line in lines.items():
        s = seasons.get(season_id)
        line.label = s.name if s else f"Season #{season_id}"
        line.year = s.year if s else 0

    ordered = sorted(lines.values(), key=lambda x: (-x.year, x.label))
    total = StatLine(label="Career", sources=set().union(*(x.sources for x in ordered)) if ordered else set())
    for line in ordered:
        for f in _SUM_FIELDS:
            setattr(total, f, getattr(total, f) + getattr(line, f))
        total.highest_score = max(total.highest_score, line.highest_score)
    return ordered, total