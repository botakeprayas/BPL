from sqlalchemy import func, select

from app.models import Season
from app.models.enums import SeasonStatus
from app.services import audit
from app.services.common import norm
from app.services.errors import ValidationError

SEASON_STATUSES = tuple(s.value for s in SeasonStatus)


def create_season(db, name, year, start_date=None, end_date=None, status="upcoming", user="admin",
                  tie_breaker_order="nrr,head_to_head,wins"):
    name = norm(name)
    if not name:
        raise ValidationError("Season name is required.")
    if status not in SEASON_STATUSES:
        raise ValidationError("Invalid season status.")
    if not 2000 <= int(year) <= 2100:
        raise ValidationError("Year looks wrong.")
    if start_date and end_date and end_date < start_date:
        raise ValidationError("End date cannot be before start date.")
    if db.scalar(select(Season.id).where(func.lower(Season.name) == name.lower())):
        raise ValidationError(f'A season named "{name}" already exists.')
    s = Season(name=name, year=int(year), start_date=start_date, end_date=end_date, status=status,
               tie_breaker_order=tie_breaker_order)
    db.add(s)
    db.flush()
    audit.log(db, "season", s.id, "create", None, audit.snapshot(s), user)
    db.commit()
    return s


def set_season_status(db, season_id, status, user="admin"):
    s = db.get(Season, season_id)
    if not s:
        raise ValidationError("Season not found.")
    if status not in SEASON_STATUSES:
        raise ValidationError("Invalid season status.")
    old = audit.snapshot(s)
    s.status = status
    db.flush()
    audit.log(db, "season", s.id, "update", old, audit.snapshot(s), user)
    db.commit()
    return s


def list_seasons(db):
    return db.scalars(select(Season).order_by(Season.year.desc(), Season.id.desc())).all()


def set_tie_breakers(db, season_id, tie_breaker_order, user="admin"):
    allowed = ("nrr", "head_to_head", "wins")
    values = [value.strip() for value in (tie_breaker_order or "").split(",") if value.strip()]
    if not values or any(value not in allowed for value in values):
        raise ValidationError("Tie breakers must be a comma-separated order using nrr, head_to_head, wins.")
    if len(set(values)) != len(values):
        raise ValidationError("Each tie breaker may be used once.")
    s = db.get(Season, season_id)
    if not s:
        raise ValidationError("Season not found.")
    old = audit.snapshot(s)
    s.tie_breaker_order = ",".join(values)
    db.flush()
    audit.log(db, "season", s.id, "tie_breakers", old, audit.snapshot(s), user)
    db.commit()
    return s