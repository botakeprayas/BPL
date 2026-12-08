"""Imported OLD records that have no ball-by-ball data.

These tables are never mixed into ball-derived tables: services combine them with live
(ball-derived) numbers only when *reading* (see services/career_stats.py).
"""
from datetime import date

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, in_values
from app.models.enums import MatchStage, ResultType


class HistoricalMatchSummary(Base):
    """One old match: final scores only. Overs are stored as legal balls (24 balls = 4.0 overs)."""

    __tablename__ = "historical_match_summaries"
    __table_args__ = (
        UniqueConstraint("season_id", "external_id", name="uq_hist_matches_season_ext"),
        CheckConstraint("team_a_id <> team_b_id", name="teams_differ"),
        CheckConstraint(
            "winner_id IS NULL OR winner_id = team_a_id OR winner_id = team_b_id",
            name="winner_is_participant",
        ),
        CheckConstraint(in_values("stage", MatchStage), name="stage_valid"),
        CheckConstraint(in_values("result_type", ResultType), name="result_type_valid"),
        CheckConstraint(
            "COALESCE(team_a_runs, 0) >= 0 AND COALESCE(team_a_wickets, 0) >= 0 "
            "AND COALESCE(team_a_balls, 0) >= 0 AND COALESCE(team_b_runs, 0) >= 0 "
            "AND COALESCE(team_b_wickets, 0) >= 0 AND COALESCE(team_b_balls, 0) >= 0",
            name="scores_nonneg",
        ),
        Index("ix_hist_matches_season_date", "season_id", "match_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id", ondelete="RESTRICT"))
    match_date: Mapped[date] = mapped_column(Date)
    external_id: Mapped[str | None] = mapped_column(String(50))  # e.g. 'M001' from the old system
    stage: Mapped[str | None] = mapped_column(String(20))
    venue: Mapped[str | None] = mapped_column(String(200))
    team_a_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    team_b_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    team_a_runs: Mapped[int | None]
    team_a_wickets: Mapped[int | None]
    team_a_balls: Mapped[int | None]
    team_b_runs: Mapped[int | None]
    team_b_wickets: Mapped[int | None]
    team_b_balls: Mapped[int | None]
    winner_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    result_type: Mapped[str | None] = mapped_column(String(20))
    margin_text: Mapped[str | None] = mapped_column(String(200))


class HistoricalPlayerStat(Base):
    """One player's old totals for one season (batting + bowling). A player can have only one
    row per season. Extra columns beyond the basics (batting_innings, not_outs, highest_score,
    bowling_innings, maidens) exist so averages can be calculated correctly."""

    __tablename__ = "historical_player_stats"
    __table_args__ = (
        UniqueConstraint("player_id", "season_id", name="uq_hist_stats_player_season"),
        CheckConstraint(
            "matches >= 0 AND batting_innings >= 0 AND not_outs >= 0 AND runs >= 0 AND balls >= 0 "
            "AND highest_score >= 0 AND fours >= 0 AND sixes >= 0 AND bowling_innings >= 0 "
            "AND balls_bowled >= 0 AND runs_conceded >= 0 AND wickets >= 0 AND maidens >= 0",
            name="counts_nonneg",
        ),
        Index("ix_hist_stats_season", "season_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"))
    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id", ondelete="RESTRICT"))
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    matches: Mapped[int] = mapped_column(default=0)
    batting_innings: Mapped[int] = mapped_column(default=0)
    not_outs: Mapped[int] = mapped_column(default=0)
    runs: Mapped[int] = mapped_column(default=0)
    balls: Mapped[int] = mapped_column(default=0)
    highest_score: Mapped[int] = mapped_column(default=0)
    fours: Mapped[int] = mapped_column(default=0)
    sixes: Mapped[int] = mapped_column(default=0)
    bowling_innings: Mapped[int] = mapped_column(default=0)
    balls_bowled: Mapped[int] = mapped_column(default=0)
    runs_conceded: Mapped[int] = mapped_column(default=0)
    wickets: Mapped[int] = mapped_column(default=0)
    maidens: Mapped[int] = mapped_column(default=0)