"""Matches before they are played: create, edit, reschedule, cancel. Every change is audit logged."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, or_, select

from app.models import AuditLog, Innings, Match, RuleSet, Season, Team
from app.models.enums import MatchStage
from app.services import audit
from app.services.common import norm
from app.services.errors import ValidationError

STAGES = tuple(s.value for s in MatchStage)

# Status -> badge. The database keeps the detailed status; screens show these four groups.
STATUS_GROUPS = {
    "upcoming": ("scheduled",),
    "live": ("toss", "live", "innings_break"),
    "completed": ("completed",),
    "cancelled": ("abandoned",),
}
_BADGES = {
    "scheduled": ("Upcoming", "upcoming"),
    "toss": ("Live: toss done", "live"),
    "live": ("Live", "live"),
    "innings_break": ("Live: innings break", "live"),
    "completed": ("Completed", "completed"),
    "abandoned": ("Cancelled", "cancelled"),
}


def status_badge(status: str) -> tuple[str, str]:
    return _BADGES.get(status, (status, "upcoming"))


def parse_local_datetime(text) -> datetime | None:
    """'2026-03-12T14:30' (browser datetime-local) or '2026-03-12 14:30'. Stored as entered
    (local tournament time, no time-zone conversion)."""
    s = norm(text)
    if not s:
        return None
    try:
        return datetime.fromisoformat(s).replace(tzinfo=None)
    except ValueError:
        raise ValidationError("Date and time must look like 2026-03-12 14:30.")


def _int(value, label):
    try:
        return int(norm(value))
    except ValueError:
        raise ValidationError(f"Choose {label}.")


def default_season(seasons):
    for wanted in ("live", "upcoming"):
        for s in seasons:
            if s.status == wanted:
                return s
    return seasons[0] if seasons else None


# ------------------------------------------------------------------ checks
def check_team_conflict(db, team_ids, when: datetime | None, exclude_id=None) -> None:
    """A team cannot have two (non-cancelled) matches at exactly the same date and time."""
    if when is None:
        return
    stmt = select(Match).where(
        Match.scheduled_at == when,
        Match.status != "abandoned",
        or_(Match.team_a_id.in_(team_ids), Match.team_b_id.in_(team_ids)),
    )
    if exclude_id:
        stmt = stmt.where(Match.id != exclude_id)
    clash = db.scalars(stmt).first()
    if clash:
        names = {t.id: t.name for t in db.scalars(select(Team).where(Team.id.in_(team_ids)))}
        who = [names[t] for t in (clash.team_a_id, clash.team_b_id) if t in names]
        raise ValidationError(
            f"{' / '.join(who)} already has a match at {when:%d %b %Y %H:%M} (match #{clash.id})."
        )


def _validated(db, data: dict, season: Season | None = None) -> dict:
    """Common validation for create and edit. Returns clean field values."""
    team_a = _int(data.get("team_a_id"), "team A")
    team_b = _int(data.get("team_b_id"), "team B")
    if team_a == team_b:
        raise ValidationError("A team cannot play itself. Choose two different teams.")
    for tid in (team_a, team_b):
        t = db.get(Team, tid)
        if not t:
            raise ValidationError("Team not found.")
        if not t.is_active:
            raise ValidationError(f"Team '{t.name}' is inactive.")
    ruleset_id = _int(data.get("ruleset_id"), "a rule set")
    if not db.get(RuleSet, ruleset_id):
        raise ValidationError("Rule set not found.")
    stage = norm(data.get("stage")) or MatchStage.LEAGUE.value
    if stage not in STAGES:
        raise ValidationError("Invalid stage.")
    venue, group = norm(data.get("venue")), norm(data.get("group_name"))
    if len(venue) > 200:
        raise ValidationError("Venue must be 200 characters or fewer.")
    if len(group) > 30:
        raise ValidationError("Group name must be 30 characters or fewer.")
    return {
        "team_a_id": team_a, "team_b_id": team_b, "ruleset_id": ruleset_id, "stage": stage,
        "venue": venue or None, "group_name": group or None,
        "scheduled_at": parse_local_datetime(data.get("scheduled_at")),
    }


# ------------------------------------------------------------------ actions
def create_match(db, data: dict, user="admin") -> Match:
    season = db.get(Season, _int(data.get("season_id"), "a season"))
    if not season:
        raise ValidationError("Season not found.")
    if season.status == "completed":
        raise ValidationError(f"Season '{season.name}' is completed. Change its status before adding matches.")
    clean = _validated(db, data)
    check_team_conflict(db, [clean["team_a_id"], clean["team_b_id"]], clean["scheduled_at"])
    m = Match(season_id=season.id, status="scheduled", **clean)
    db.add(m)
    db.flush()
    audit.log(db, "match", m.id, "create", None, audit.snapshot(m), user)
    db.commit()
    return m


def _editable(m: Match) -> None:
    if m.status == "abandoned":
        raise ValidationError("This match is cancelled. Reinstate it first to edit it.")
    if m.status != "scheduled":
        raise ValidationError("Only matches that have not started can be edited.")


def update_match(db, match_id: int, data: dict, user="admin") -> Match:
    m = db.get(Match, match_id)
    if not m:
        raise ValidationError("Match not found.")
    _editable(m)
    clean = _validated(db, data)
    check_team_conflict(db, [clean["team_a_id"], clean["team_b_id"]], clean["scheduled_at"], exclude_id=m.id)
    changed = [k for k, v in clean.items() if getattr(m, k) != v]
    if not changed:
        return m
    old = audit.snapshot(m)
    for k, v in clean.items():
        setattr(m, k, v)
    db.flush()
    action = "reschedule" if changed == ["scheduled_at"] else "update"
    audit.log(db, "match", m.id, action, old, audit.snapshot(m), user)
    db.commit()
    return m


def reschedule_match(db, match_id: int, new_time, reason="", user="admin") -> Match:
    m = db.get(Match, match_id)
    if not m:
        raise ValidationError("Match not found.")
    _editable(m)
    when = parse_local_datetime(new_time)
    if when is None:
        raise ValidationError("Enter the new date and time.")
    check_team_conflict(db, [m.team_a_id, m.team_b_id], when, exclude_id=m.id)
    if m.scheduled_at == when:
        raise ValidationError("That is already the match time.")
    old = audit.snapshot(m)
    m.scheduled_at = when
    db.flush()
    audit.log(db, "match", m.id, "reschedule", old, {**audit.snapshot(m), "reason": norm(reason) or None}, user)
    db.commit()
    return m


def cancel_match(db, match_id: int, reason="", user="admin") -> Match:
    m = db.get(Match, match_id)
    if not m:
        raise ValidationError("Match not found.")
    if m.status not in ("scheduled", "toss"):
        raise ValidationError("Only matches that have not started can be cancelled.")
    old = audit.snapshot(m)
    m.status, m.result_type, m.margin_text = "abandoned", "abandoned", norm(reason)[:200] or "Cancelled"
    db.flush()
    audit.log(db, "match", m.id, "cancel", old, {**audit.snapshot(m), "reason": norm(reason) or None}, user)
    db.commit()
    return m


def reinstate_match(db, match_id: int, user="admin") -> Match:
    m = db.get(Match, match_id)
    if not m:
        raise ValidationError("Match not found.")
    if m.status != "abandoned":
        raise ValidationError("Only cancelled matches can be reinstated.")
    if db.scalar(select(func.count()).select_from(Innings).where(Innings.match_id == m.id)):
        raise ValidationError("This match already has scoring data and cannot be reinstated.")
    clash_teams = [m.team_a_id, m.team_b_id]
    check_team_conflict(db, clash_teams, m.scheduled_at, exclude_id=m.id)
    old = audit.snapshot(m)
    m.status, m.result_type, m.margin_text = "scheduled", None, None
    db.flush()
    audit.log(db, "match", m.id, "reinstate", old, audit.snapshot(m), user)
    db.commit()
    return m


# ------------------------------------------------------------------ queries
def list_matches(db, season_id: int, group: str | None = None):
    stmt = select(Match).where(Match.season_id == season_id).order_by(
        Match.scheduled_at.is_(None), Match.scheduled_at, Match.round_no, Match.id
    )
    if group in STATUS_GROUPS:
        stmt = stmt.where(Match.status.in_(STATUS_GROUPS[group]))
    return db.scalars(stmt).all()


def group_counts(db, season_id: int) -> dict[str, int]:
    rows = dict(db.execute(
        select(Match.status, func.count()).where(Match.season_id == season_id).group_by(Match.status)
    ).all())
    counts = {g: sum(rows.get(s, 0) for s in statuses) for g, statuses in STATUS_GROUPS.items()}
    counts["all"] = sum(rows.values())
    return counts


_SHOW = ("team_a_id", "team_b_id", "ruleset_id", "stage", "venue", "group_name", "scheduled_at", "status", "margin_text")


def match_history(db, match_id: int):
    """Audit trail for one match: [{action, when, user, changes: [(field, old, new)], reason}]."""
    rows = db.scalars(
        select(AuditLog).where(AuditLog.entity == "match", AuditLog.entity_id == match_id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    ).all()
    out = []
    for r in rows:
        old, new = r.old_json or {}, r.new_json or {}
        changes = [(k, old.get(k), new.get(k)) for k in _SHOW if k in new and old.get(k) != new.get(k)] if old else []
        out.append({"action": r.action, "when": r.created_at, "user": r.user_name,
                    "changes": changes, "reason": new.get("reason")})
    return out