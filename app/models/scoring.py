from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ScorerLock(Base):
    """Who is scoring a match right now. One row per match; it expires if the scorer goes idle."""

    __tablename__ = "scorer_locks"
    __table_args__ = (UniqueConstraint("match_id", name="uq_scorer_locks_match"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="RESTRICT"))
    owner_id: Mapped[str] = mapped_column(String(64))  # random id kept in the scorer's login session
    owner_label: Mapped[str] = mapped_column(String(100))
    acquired_at: Mapped[datetime] = mapped_column(DateTime)  # naive UTC
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime)  # naive UTC


class ScoringRequest(Base):
    """Every scoring action carries a one-time request id. Seeing the same id twice (a double tap or a
    retried request) means the action already happened, so it is ignored instead of scoring a ball twice."""

    __tablename__ = "scoring_requests"
    __table_args__ = (
        UniqueConstraint("request_id", name="uq_scoring_requests_request_id"),
        Index("ix_scoring_requests_match", "match_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[str] = mapped_column(String(64))
    match_id: Mapped[int] = mapped_column(ForeignKey("matches.id", ondelete="RESTRICT"))
    action: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)