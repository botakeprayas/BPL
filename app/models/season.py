from datetime import date

from sqlalchemy import CheckConstraint, Date, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, in_values
from app.models.enums import SeasonStatus


class Season(Base):
    __tablename__ = "seasons"
    __table_args__ = (
        UniqueConstraint("name", name="uq_seasons_name"),
        CheckConstraint(in_values("status", SeasonStatus), name="status_valid"),
        CheckConstraint(
            "start_date IS NULL OR end_date IS NULL OR end_date >= start_date", name="dates_ordered"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    year: Mapped[int]
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default=SeasonStatus.UPCOMING.value)
    tie_breaker_order: Mapped[str] = mapped_column(
        String(100), default="nrr,head_to_head,wins", server_default="nrr,head_to_head,wins"
    )
