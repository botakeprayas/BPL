"""Team master data. No FastAPI imports: easy to unit test."""
import re

from sqlalchemy import func, select

from app.models import Team
from app.services import audit
from app.services.common import norm
from app.services.errors import ValidationError

DEFAULT_COLOR = "#0b5d3b"


def _ensure_name_free(db, name, exclude_id=None):
    stmt = select(Team.id).where(func.lower(Team.name) == name.lower())
    if exclude_id:
        stmt = stmt.where(Team.id != exclude_id)
    if db.scalar(stmt):
        raise ValidationError(f'A team named "{name}" already exists.')


def clean_team(name, short_name, color):
    name = norm(name)
    if not name:
        raise ValidationError("Team name is required.")
    short = norm(short_name).upper() or name[:3].upper()
    if len(short) > 10:
        raise ValidationError("Short name must be 10 characters or fewer.")
    color = (color or DEFAULT_COLOR).strip()
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValidationError("Color must look like #0b5d3b.")
    return name, short, color


def create_team(db, name, short_name="", color="", logo_path=None, user="admin"):
    name, short, color = clean_team(name, short_name, color)
    _ensure_name_free(db, name)
    team = Team(name=name, short_name=short, color=color, logo_path=logo_path)
    db.add(team)
    db.flush()
    audit.log(db, "team", team.id, "create", None, audit.snapshot(team), user)
    db.commit()
    return team


def update_team(db, team_id, name, short_name="", color="", logo_path=None, user="admin"):
    team = db.get(Team, team_id)
    if not team:
        raise ValidationError("Team not found.")
    name, short, color = clean_team(name, short_name, color)
    _ensure_name_free(db, name, exclude_id=team.id)
    old = audit.snapshot(team)
    team.name, team.short_name, team.color = name, short, color
    if logo_path:
        team.logo_path = logo_path
    db.flush()
    audit.log(db, "team", team.id, "update", old, audit.snapshot(team), user)
    db.commit()
    return team


def set_team_active(db, team_id, active: bool, user="admin"):
    """Teams are never hard-deleted (matches will reference them). Deactivate instead."""
    team = db.get(Team, team_id)
    if not team:
        raise ValidationError("Team not found.")
    old = audit.snapshot(team)
    team.is_active = active
    db.flush()
    audit.log(db, "team", team.id, "activate" if active else "deactivate", old, audit.snapshot(team), user)
    db.commit()
    return team


def list_teams(db, include_inactive=True):
    stmt = select(Team).order_by(Team.name)
    if not include_inactive:
        stmt = stmt.where(Team.is_active.is_(True))
    return db.scalars(stmt).all()