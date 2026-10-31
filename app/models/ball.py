from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, in_values
from app.models.enums import ExtraType, WicketType


class Ball(Base):
    """One delivery = one immutable event. Scores/stats are DERIVED from these rows.

    Rules for code that uses this table:
    * Never UPDATE a ball to correct it, except setting is_deleted (undo). Corrections =
      soft-delete + insert a new ball.
    * seq_no only ever increases per innings (deleted balls keep their number).
    * over_no is 0-based. ball_in_over = legal balls completed in that over after this delivery
      (an illegal delivery before the first legal one has 0). Several rows can therefore share
      (over_no, ball_in_over); seq_no is the true order.
    """

    __tablename__ = "balls"
    __table_args__ = (
        UniqueConstraint("innings_id", "seq_no", name="uq_balls_innings_seq"),
        CheckConstraint("seq_no >= 1", name="seq_no_positive"),
        CheckConstraint("over_no >= 0", name="over_no_nonneg"),
        CheckConstraint("ball_in_over >= 0", name="ball_in_over_nonneg"),
        CheckConstraint("runs_off_bat >= 0", name="runs_off_bat_nonneg"),
        CheckConstraint("extra_runs >= 0", name="extra_runs_nonneg"),
        CheckConstraint(in_values("extra_type", ExtraType), name="extra_type_valid"),
        CheckConstraint(in_values("wicket_type", WicketType), name="wicket_type_valid"),
        CheckConstraint(
            "(is_wicket AND wicket_type IS NOT NULL) OR (NOT is_wicket AND wicket_type IS NULL)",
            name="wicket_consistent",
        ),
        CheckConstraint("extra_type <> 'none' OR extra_runs = 0", name="extra_runs_need_type"),
        Index("ix_balls_innings_deleted_seq", "innings_id", "is_deleted", "seq_no"),
        Index("ix_balls_striker", "striker_id"),
        Index("ix_balls_bowler", "bowler_id"),
        Index("ix_balls_player_out", "player_out_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    innings_id: Mapped[int] = mapped_column(ForeignKey("innings.id", ondelete="RESTRICT"))
    seq_no: Mapped[int]
    over_no: Mapped[int]
    ball_in_over: Mapped[int]
    legal_ball_flag: Mapped[bool] = mapped_column(Boolean)
    striker_id: Mapped[int] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"))
    non_striker_id: Mapped[int | None] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"))
    bowler_id: Mapped[int] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"))
    runs_off_bat: Mapped[int] = mapped_column(default=0)
    extra_type: Mapped[str] = mapped_column(String(10), default=ExtraType.NONE.value)
    extra_runs: Mapped[int] = mapped_column(default=0)
    is_wicket: Mapped[bool] = mapped_column(Boolean, default=False)
    wicket_type: Mapped[str | None] = mapped_column(String(25))
    player_out_id: Mapped[int | None] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"))
    fielder_id: Mapped[int | None] = mapped_column(ForeignKey("players.id", ondelete="RESTRICT"))
    is_free_hit: Mapped[bool] = mapped_column(Boolean, default=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[str | None] = mapped_column(String(100))
