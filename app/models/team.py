from sqlalchemy import Boolean, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Team(Base):
    __tablename__ = "teams"
    __table_args__ = (UniqueConstraint("name", name="uq_teams_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    short_name: Mapped[str] = mapped_column(String(10))
    logo_path: Mapped[str | None] = mapped_column(String(255))
    color: Mapped[str | None] = mapped_column(String(9))  # hex like "#FF0000"
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
