from sqlalchemy import Boolean, CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, in_values
from app.models.enums import InningsStatus


class Innings(Base):
    """One batting innings. A super over is just another Innings with is_super_over=True.

    opening_* are the players chosen in the match-start wizard (setup data). Once balls exist,
    who is on strike is derived from the balls, never stored here.

    overs_limit / target_override / override_reason hold a MANUAL change an admin made (rain, light):
    fewer overs for this innings and/or a hand-set target. Every change is also written to the audit log.
    """

    __tablename__ = "innings"
    __table_args__ = (
        UniqueConstraint("match_id", "innings_no", name="uq_innings_match_innings_no"),
        CheckConstraint("innings_no >= 1", name="innings_no_positive"),
        CheckConstraint("batting_team_id <> bowling_team_id", name="teams_differ"),
        CheckConstraint(in_values("status", InningsStatus), name="status_valid"),
        CheckConstraint(
            "opening_striker_id IS NULL OR opening_non_striker_id IS NULL "
            "OR opening_striker_id <> opening_non_striker_id",
            name="openers_differ",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="RESTRICT"))
    innings_no: Mapped[int]
    batting_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    bowling_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(20), default=InningsStatus.NOT_STARTED.value)
    is_super_over: Mapped[bool] = mapped_column(Boolean, default=False)
    opening_striker_id: Mapped[int | None] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"))
    opening_non_striker_id: Mapped[int | None] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"))
    opening_bowler_id: Mapped[int | None] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"))
    overs_limit: Mapped[int | None] = mapped_column(default=None)  # reduced overs for this innings
    target_override: Mapped[int | None] = mapped_column(default=None)  # manual revised target (chasing innings)
    override_reason: Mapped[str | None] = mapped_column(String(200), default=None)