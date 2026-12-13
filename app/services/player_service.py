"""Player master data. Stored values are the enum values the database CHECK constraints allow;
the *_LABELS dicts map them to display text."""
from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload

from app.models import Player, TeamMembership
from app.models.enums import BattingStyle, BowlingStyle, PlayerRole
from app.services import audit
from app.services.common import age_on, norm
from app.services.errors import DuplicateWarning, ValidationError

ROLE_LABELS = {
    PlayerRole.BATTER.value: "Batter",
    PlayerRole.BOWLER.value: "Bowler",
    PlayerRole.ALL_ROUNDER.value: "All-rounder",
    PlayerRole.WICKET_KEEPER.value: "Wicket-keeper",
}
BATTING_LABELS = {
    BattingStyle.RIGHT_HAND.value: "Right-hand",
    BattingStyle.LEFT_HAND.value: "Left-hand",
}
BOWLING_LABELS = {
    BowlingStyle.NONE.value: "Does not bowl",
    BowlingStyle.RIGHT_ARM_PACE.value: "Right-arm pace",
    BowlingStyle.LEFT_ARM_PACE.value: "Left-arm pace",
    BowlingStyle.RIGHT_ARM_SPIN.value: "Right-arm spin",
    BowlingStyle.LEFT_ARM_SPIN.value: "Left-arm spin",
}
MIN_AGE, MAX_AGE = 5, 80  # data-entry sanity limits, not tournament rules

_LAST = func.lower(func.coalesce(Player.last_name, ""))  # last_name may be NULL in old data


def _choice(value, allowed: dict, label: str):
    v = norm(value)
    if not v:
        return None
    if v not in allowed:
        raise ValidationError(f"Invalid {label}.")
    return v


def clean_player(data: dict) -> dict:
    today = date.today()
    d = {"first_name": norm(data.get("first_name")), "last_name": norm(data.get("last_name"))}
    if not d["first_name"]:
        raise ValidationError("First name is required.")
    dob = data.get("date_of_birth")
    if dob:
        if dob > today:
            raise ValidationError("Date of birth cannot be in the future.")
        if not MIN_AGE <= age_on(dob, today) <= MAX_AGE:
            raise ValidationError(f"Date of birth gives an age outside {MIN_AGE}-{MAX_AGE}. Please check it.")
    d["date_of_birth"] = dob or None
    age_txt = norm(data.get("age_note"))
    if age_txt and not (age_txt.isdigit() and MIN_AGE <= int(age_txt) <= MAX_AGE):
        raise ValidationError(f"Age must be a number between {MIN_AGE} and {MAX_AGE}.")
    d["age_note"] = age_txt or None
    phone = norm(data.get("phone"))
    if phone:
        digits = sum(c.isdigit() for c in phone)
        if not 7 <= digits <= 15 or any(c not in "+-() 0123456789" for c in phone):
            raise ValidationError("Phone number looks invalid.")
    d["phone"] = phone or None
    d["batting_style"] = _choice(data.get("batting_style"), BATTING_LABELS, "batting style")
    d["bowling_style"] = _choice(data.get("bowling_style"), BOWLING_LABELS, "bowling style")
    d["role"] = _choice(data.get("role"), ROLE_LABELS, "role")
    return d


def find_duplicate_players(db, first_name, last_name, exclude_id=None):
    stmt = select(Player).where(
        func.lower(Player.first_name) == norm(first_name).lower(),
        norm(last_name).lower() == _LAST,
    )
    if exclude_id:
        stmt = stmt.where(Player.id != exclude_id)
    return db.scalars(stmt).all()


def create_player(db, data: dict, photo_path=None, force=False, user="admin"):
    clean = clean_player(data)
    if not force:
        dups = find_duplicate_players(db, clean["first_name"], clean["last_name"])
        if dups:
            raise DuplicateWarning(dups)
    p = Player(**clean, photo_path=photo_path, is_active=True)
    db.add(p)
    db.flush()
    audit.log(db, "player", p.id, "create", None, audit.snapshot(p), user)
    db.commit()
    return p


def update_player(db, player_id, data: dict, photo_path=None, force=False, user="admin"):
    p = db.get(Player, player_id)
    if not p:
        raise ValidationError("Player not found.")
    clean = clean_player(data)
    renamed = (clean["first_name"].lower(), clean["last_name"].lower()) != (
        p.first_name.lower(),
        (p.last_name or "").lower(),
    )
    if renamed and not force:
        dups = find_duplicate_players(db, clean["first_name"], clean["last_name"], exclude_id=p.id)
        if dups:
            raise DuplicateWarning(dups)
    old = audit.snapshot(p)
    for k, v in clean.items():
        setattr(p, k, v)
    if photo_path:
        p.photo_path = photo_path
    db.flush()
    audit.log(db, "player", p.id, "update", old, audit.snapshot(p), user)
    db.commit()
    return p


def set_player_active(db, player_id, active: bool, user="admin"):
    p = db.get(Player, player_id)
    if not p:
        raise ValidationError("Player not found.")
    old = audit.snapshot(p)
    p.is_active = active
    db.flush()
    audit.log(db, "player", p.id, "activate" if active else "deactivate", old, audit.snapshot(p), user)
    db.commit()
    return p


def list_players(db, q=None, role=None, status="active", team_id=None):
    stmt = select(Player).order_by(Player.first_name, Player.last_name)
    if q:
        like = f"%{q.strip().lower()}%"
        full_name = func.lower(Player.first_name + " " + func.coalesce(Player.last_name, ""))
        stmt = stmt.where(or_(full_name.like(like), func.lower(func.coalesce(Player.phone, "")).like(like)))
    if role:
        stmt = stmt.where(Player.role == role)
    if status == "active":
        stmt = stmt.where(Player.is_active.is_(True))
    elif status == "inactive":
        stmt = stmt.where(Player.is_active.is_(False))
    if team_id:
        sub = select(TeamMembership.player_id).where(
            TeamMembership.team_id == team_id, TeamMembership.left_on.is_(None)
        )
        stmt = stmt.where(Player.id.in_(sub))
    return db.scalars(stmt).all()


def current_teams(db, player_ids):
    """{player_id: ['Team · Season', ...]} for open memberships."""
    if not player_ids:
        return {}
    rows = db.scalars(
        select(TeamMembership)
        .where(TeamMembership.player_id.in_(player_ids), TeamMembership.left_on.is_(None))
        .options(joinedload(TeamMembership.team), joinedload(TeamMembership.season))
    ).all()
    out: dict[int, list[str]] = {}
    for m in rows:
        out.setdefault(m.player_id, []).append(f"{m.team.name} · {m.season.name}")
    return out