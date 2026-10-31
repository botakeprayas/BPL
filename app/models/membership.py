from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.player import Player
    from app.models.season import Season
    from app.models.team import Team


class TeamMembership(Base):
    """Which player belongs to which team, in which season, between which dates.

    A transfer = set left_on on the old row and insert a new row. Old rows are never edited
    otherwise, so history (and every old Ball/MatchPlayer record) stays correct.
    """

    __tablename__ = "team_memberships"
    __table_args__ = (
        CheckConstraint("left_on IS NULL OR left_on >= joined_on", name="dates_ordered"),
        # Only ONE open (left_on IS NULL) membership per player per season.
        Index(
            "uq_team_memberships_active_player_season",
            "player_id",
            "season_id",
            unique=True,
            sqlite_where=text("left_on IS NULL"),
            postgresql_where=text("left_on IS NULL"),
        ),
        Index("ix_team_memberships_team_season", "team_id", "season_id"),
        Index("ix_team_memberships_player", "player_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"))
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id", ondelete="RESTRICT"))
    jersey_no: Mapped[int | None]
    is_captain: Mapped[bool] = mapped_column(Boolean, default=False)
    is_vice_captain: Mapped[bool] = mapped_column(Boolean, default=False)
    joined_on: Mapped[date] = mapped_column(Date)
    left_on: Mapped[date | None] = mapped_column(Date)

    # Read-only convenience links (no schema change).
    player: Mapped["Player"] = relationship()
    team: Mapped["Team"] = relationship()
    season: Mapped["Season"] = relationship()