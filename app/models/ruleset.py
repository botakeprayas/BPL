from sqlalchemy import Boolean, CheckConstraint, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class RuleSet(Base):
    """All tournament rules as data. Deliberately NO Python defaults on rule columns:
    nothing about the rules is hardcoded; whoever creates a RuleSet must state every rule."""

    __tablename__ = "rule_sets"
    __table_args__ = (
        UniqueConstraint("name", name="uq_rule_sets_name"),
        CheckConstraint("overs_per_innings > 0", name="overs_positive"),
        CheckConstraint("players_per_team >= 2", name="players_min"),
        CheckConstraint(
            "max_overs_per_bowler IS NULL OR max_overs_per_bowler > 0", name="bowler_overs_positive"
        ),
        CheckConstraint("wide_runs >= 0", name="wide_runs_nonneg"),
        CheckConstraint("noball_runs >= 0", name="noball_runs_nonneg"),
        CheckConstraint(
            "powerplay_overs >= 0 AND powerplay_overs <= overs_per_innings", name="powerplay_range"
        ),
        CheckConstraint(
            "points_win >= 0 AND points_tie >= 0 AND points_noresult >= 0", name="points_nonneg"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    overs_per_innings: Mapped[int]
    players_per_team: Mapped[int]
    max_overs_per_bowler: Mapped[int | None]  # NULL = no limit
    wide_runs: Mapped[int]
    noball_runs: Mapped[int]
    free_hit_on_noball: Mapped[bool] = mapped_column(Boolean)
    wide_rebowl: Mapped[bool] = mapped_column(Boolean)  # True = a wide does not count as a legal ball
    last_man_batting_allowed: Mapped[bool] = mapped_column(Boolean)
    super_over_enabled: Mapped[bool] = mapped_column(Boolean)
    powerplay_overs: Mapped[int]
    points_win: Mapped[int]
    points_tie: Mapped[int]
    points_noresult: Mapped[int]
    mvp_run_points: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    mvp_wicket_points: Mapped[int] = mapped_column(Integer, default=20, server_default="20")
    mvp_four_points: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    mvp_six_points: Mapped[int] = mapped_column(Integer, default=10, server_default="10")
    mvp_pom_points: Mapped[int] = mapped_column(Integer, default=25, server_default="25")
