from sqlalchemy import Boolean, CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, in_values
from app.models.enums import InningsStatus


class Innings(Base):
    """One batting innings. A super over is just another Innings with is_super_over=True."""

    __tablename__ = "innings"
    __table_args__ = (
        UniqueConstraint("match_id", "innings_no", name="uq_innings_match_innings_no"),
        CheckConstraint("innings_no >= 1", name="innings_no_positive"),
        CheckConstraint("batting_team_id <> bowling_team_id", name="teams_differ"),
        CheckConstraint(in_values("status", InningsStatus), name="status_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="RESTRICT"))
    innings_no: Mapped[int]
    batting_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    bowling_team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(20), default=InningsStatus.NOT_STARTED.value)
    is_super_over: Mapped[bool] = mapped_column(Boolean, default=False)
