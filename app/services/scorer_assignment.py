from sqlalchemy import select

from app.models import ScorerAssignment
from app.services.errors import ValidationError


def assign(db, match_id: int, scorer_id: str, scorer_label: str, user: str = "admin") -> ScorerAssignment:
    scorer_id = (scorer_id or "").strip()
    scorer_label = (scorer_label or "").strip()
    if not scorer_id or not scorer_label:
        raise ValidationError("Scorer ID and label are required.")
    if len(scorer_id) > 64 or len(scorer_label) > 100:
        raise ValidationError("Scorer details are too long.")
    existing = db.scalar(select(ScorerAssignment).where(
        ScorerAssignment.match_id == match_id,
        ScorerAssignment.scorer_id == scorer_id,
    ))
    if existing:
        existing.scorer_label = scorer_label
    else:
        existing = ScorerAssignment(
            match_id=match_id,
            scorer_id=scorer_id,
            scorer_label=scorer_label,
            assigned_by=user,
        )
        db.add(existing)
    db.commit()
    return existing


def remove(db, match_id: int, scorer_id: str) -> None:
    row = db.scalar(select(ScorerAssignment).where(
        ScorerAssignment.match_id == match_id,
        ScorerAssignment.scorer_id == scorer_id,
    ))
    if row:
        db.delete(row)
        db.commit()


def is_allowed(db, match_id: int, scorer_id: str, is_admin: bool) -> bool:
    if is_admin:
        return True
    assigned = db.scalars(select(ScorerAssignment).where(
        ScorerAssignment.match_id == match_id
    )).all()
    if not assigned:
        return True
    return any(row.scorer_id == scorer_id for row in assigned)

