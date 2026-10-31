from datetime import date

from sqlalchemy import Boolean, CheckConstraint, Date, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, in_values
from app.models.enums import BattingStyle, BowlingStyle, PlayerRole


class Player(TimestampMixin, Base):
    """A person. Identity is permanent: never copied per team or season (see TeamMembership)."""

    __tablename__ = "players"
    __table_args__ = (
        CheckConstraint(in_values("batting_style", BattingStyle), name="batting_style_valid"),
        CheckConstraint(in_values("bowling_style", BowlingStyle), name="bowling_style_valid"),
        CheckConstraint(in_values("role", PlayerRole), name="role_valid"),
        Index("ix_players_name", "last_name", "first_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str | None] = mapped_column(String(100))
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    age_note: Mapped[str | None] = mapped_column(String(100))  # e.g. "approx 25" when DOB unknown
    phone: Mapped[str | None] = mapped_column(String(20))  # not unique: families/friends share phones
    batting_style: Mapped[str | None] = mapped_column(String(20))
    bowling_style: Mapped[str | None] = mapped_column(String(20))
    role: Mapped[str | None] = mapped_column(String(20))
    photo_path: Mapped[str | None] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # Python-only helpers (not columns, so no migration needed).
    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name or ''}".strip()

    @property
    def age(self) -> int | None:
        if self.date_of_birth:
            today, dob = date.today(), self.date_of_birth
            return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
        if self.age_note and self.age_note.isdigit():
            return int(self.age_note)
        return None