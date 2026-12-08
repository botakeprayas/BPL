from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ExternalRef(Base):
    """Maps an id from an old system/file (e.g. 'P001', 'T01') to our permanent id.

    This is what makes re-importing the same file safe: the second time, 'P001' is recognised
    and no duplicate player is created. object_id has no foreign key because it points at a
    team or a player depending on `entity` (teams and players are never hard-deleted).
    """

    __tablename__ = "external_refs"
    __table_args__ = (
        UniqueConstraint("entity", "external_id", name="uq_external_refs_entity_ext"),
        CheckConstraint("entity IN ('team', 'player')", name="entity_valid"),
        Index("ix_external_refs_entity_object", "entity", "object_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[str] = mapped_column(String(20))
    external_id: Mapped[str] = mapped_column(String(50))
    object_id: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )