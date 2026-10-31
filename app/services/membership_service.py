"""Team membership (player <-> team <-> season, with dates). History is never overwritten:
a transfer closes the old row (left_on) and opens a new one."""
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.models import Player, Season, Team, TeamMembership
from app.services import audit
from app.services.errors import ValidationError


def active_membership(db, player_id, season_id):
    return db.scalar(
        select(TeamMembership).where(
            TeamMembership.player_id == player_id,
            TeamMembership.season_id == season_id,
            TeamMembership.left_on.is_(None),
        )
    )


def _open_members(db, team_id, season_id, exclude_id=None):
    stmt = select(TeamMembership).where(
        TeamMembership.team_id == team_id,
        TeamMembership.season_id == season_id,
        TeamMembership.left_on.is_(None),
    )
    if exclude_id:
        stmt = stmt.where(TeamMembership.id != exclude_id)
    return db.scalars(stmt).all()


def _check_jersey(db, team_id, season_id, jersey_no, exclude_id=None):
    if jersey_no is None:
        return
    if not 0 <= jersey_no <= 999:
        raise ValidationError("Jersey number must be between 0 and 999.")
    if any(m.jersey_no == jersey_no for m in _open_members(db, team_id, season_id, exclude_id)):
        raise ValidationError(f"Jersey {jersey_no} is already taken in this team for this season.")


def assign_player(db, player_id, team_id, season_id, jersey_no=None, joined_on=None, user="admin"):
    player, team, season = db.get(Player, player_id), db.get(Team, team_id), db.get(Season, season_id)
    if not (player and team and season):
        raise ValidationError("Player, team or season not found.")
    if not player.is_active:
        raise ValidationError("Player is inactive.")
    if not team.is_active:
        raise ValidationError("Team is inactive.")
    if active_membership(db, player_id, season_id):
        raise ValidationError("This player already has an active team in this season. Use Transfer instead.")
    _check_jersey(db, team_id, season_id, jersey_no)
    m = TeamMembership(
        player_id=player_id,
        team_id=team_id,
        season_id=season_id,
        jersey_no=jersey_no,
        joined_on=joined_on or date.today(),
    )
    db.add(m)
    db.flush()
    audit.log(db, "membership", m.id, "assign", None, audit.snapshot(m), user)
    db.commit()
    return m


def transfer_player(db, player_id, to_team_id, season_id, on_date=None, jersey_no=None, user="admin"):
    """Close the current membership (left_on) and open a new one. Old row is kept intact."""
    cur = active_membership(db, player_id, season_id)
    if not cur:
        raise ValidationError("Player has no active team in this season. Assign first.")
    new_team = db.get(Team, to_team_id)
    if not new_team or not new_team.is_active:
        raise ValidationError("Target team not found or inactive.")
    if cur.team_id == to_team_id:
        raise ValidationError("Player is already in that team.")
    on_date = on_date or date.today()
    if on_date < cur.joined_on:
        raise ValidationError("Transfer date cannot be before the player joined the current team.")
    _check_jersey(db, to_team_id, season_id, jersey_no)
    old = audit.snapshot(cur)
    cur.left_on = on_date
    db.flush()  # close the old row BEFORE inserting the new one (partial unique index)
    new = TeamMembership(
        player_id=player_id,
        team_id=to_team_id,
        season_id=season_id,
        jersey_no=jersey_no,
        joined_on=on_date,
    )
    db.add(new)
    db.flush()
    audit.log(
        db, "membership", new.id, "transfer", old,
        {"closed": audit.snapshot(cur), "opened": audit.snapshot(new)}, user,
    )
    db.commit()
    return new


def set_roles(db, membership_id, jersey_no, role, user="admin"):
    """role: 'captain' | 'vice' | 'none'. One captain and one vice per team per season."""
    m = db.get(TeamMembership, membership_id)
    if not m:
        raise ValidationError("Membership not found.")
    if m.left_on is not None:
        raise ValidationError("Cannot edit a past membership.")
    if role not in ("captain", "vice", "none"):
        raise ValidationError("Invalid role.")
    _check_jersey(db, m.team_id, m.season_id, jersey_no, exclude_id=m.id)
    old = audit.snapshot(m)
    for other in _open_members(db, m.team_id, m.season_id, exclude_id=m.id):
        if (role == "captain" and other.is_captain) or (role == "vice" and other.is_vice_captain):
            o_old = audit.snapshot(other)
            if role == "captain":
                other.is_captain = False
            else:
                other.is_vice_captain = False
            db.flush()
            audit.log(db, "membership", other.id, "update", o_old, audit.snapshot(other), user)
    m.jersey_no = jersey_no
    m.is_captain, m.is_vice_captain = role == "captain", role == "vice"
    db.flush()
    audit.log(db, "membership", m.id, "update", old, audit.snapshot(m), user)
    db.commit()
    return m


def player_history(db, player_id):
    return db.scalars(
        select(TeamMembership)
        .where(TeamMembership.player_id == player_id)
        .options(joinedload(TeamMembership.team), joinedload(TeamMembership.season))
        .order_by(TeamMembership.joined_on.desc(), TeamMembership.id.desc())
    ).all()


def season_roster(db, season_id):
    rows = db.scalars(
        select(TeamMembership)
        .where(TeamMembership.season_id == season_id)
        .options(joinedload(TeamMembership.player), joinedload(TeamMembership.team))
        .order_by(TeamMembership.team_id, TeamMembership.jersey_no)
    ).all()
    return [m for m in rows if m.left_on is None], [m for m in rows if m.left_on is not None]