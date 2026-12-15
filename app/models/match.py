from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, in_values
from app.models.enums import MatchStage, MatchStatus, ResultType, TossDecision


class Match(Base):
    """A fixture. winner_id/result_type/margin_text are written by the match-completion service
    from the balls; they are a cached result, never typed in by hand."""

    __tablename__ = "matches"
    __table_args__ = (
        CheckConstraint("team_a_id <> team_b_id", name="teams_differ"),
        CheckConstraint(
            "toss_winner_id IS NULL OR toss_winner_id = team_a_id OR toss_winner_id = team_b_id",
            name="toss_winner_is_participant",
        ),
        CheckConstraint(
            "winner_id IS NULL OR winner_id = team_a_id OR winner_id = team_b_id",
            name="winner_is_participant",
        ),
        CheckConstraint(in_values("stage", MatchStage), name="stage_valid"),
        CheckConstraint(in_values("status", MatchStatus), name="status_valid"),
        CheckConstraint(in_values("toss_decision", TossDecision), name="toss_decision_valid"),
        CheckConstraint(in_values("result_type", ResultType), name="result_type_valid"),
        Index("ix_matches_season_status", "season_id", "status"),
        Index("ix_matches_scheduled_at", "scheduled_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id", ondelete="RESTRICT"))
    team_a_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    team_b_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    ruleset_id: Mapped[int] = mapped_column(ForeignKey("rule_sets.id", ondelete="RESTRICT"))
    venue: Mapped[str | None] = mapped_column(String(200))
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False))
    stage: Mapped[str] = mapped_column(String(20), default=MatchStage.LEAGUE.value)
    status: Mapped[str] = mapped_column(String(20), default=MatchStatus.SCHEDULED.value)
    toss_winner_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    toss_decision: Mapped[str | None] = mapped_column(String(10))
    result_type: Mapped[str | None] = mapped_column(String(20))
    winner_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    margin_text: Mapped[str | None] = mapped_column(String(200))
    player_of_match_id: Mapped[int | None] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"))
    group_name: Mapped[str | None] = mapped_column(String(30))  # e.g. "A" for group-stage fixtures
    round_no: Mapped[int | None]  # round within the fixture list (round robin: 1, 2, 3...)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class MatchPlayer(Base):
    """Squad of one match (who was in which team that day). Separate from TeamMembership so a
    match keeps its own record even if memberships change later."""

    __tablename__ = "match_players"
    __table_args__ = (
        UniqueConstraint("match_id", "player_id", name="uq_match_players_match_player"),
        Index("ix_match_players_match_team", "match_id", "team_id"),
        Index("ix_match_players_player", "player_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="RESTRICT"))
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"))
    batting_order: Mapped[int | None]
    is_substitute: Mapped[bool] = mapped_column(Boolean, default=False)
    is_playing: Mapped[bool] = mapped_column(Boolean, default=True)


class ScorerAssignment(Base):
    """Optional per-match scorer restriction. An unassigned match keeps legacy open scoring."""

    __tablename__ = "scorer_assignments"
    __table_args__ = (
        UniqueConstraint("match_id", "scorer_id", name="uq_scorer_assignment_match_scorer"),
        Index("ix_scorer_assignments_match", "match_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"))
    scorer_id: Mapped[str] = mapped_column(String(64))
    scorer_label: Mapped[str] = mapped_column(String(100))
    assigned_by: Mapped[str] = mapped_column(String(100), default="admin")