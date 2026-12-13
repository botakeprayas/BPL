"""Rule sets (tournament rules as data). Presets are only STARTING VALUES for the form:
every number is editable and nothing else in the code reads these constants."""
from sqlalchemy import func, select

from app.models import Match, RuleSet
from app.services import audit
from app.services.common import norm
from app.services.errors import ValidationError

# (field, label, help)
NUMBER_FIELDS = [
    ("overs_per_innings", "Overs per innings", "Maximum overs each team bats."),
    ("players_per_team", "Players per team", "Players on the field / in the batting line-up."),
    ("max_overs_per_bowler", "Max overs per bowler", "Leave empty for no limit."),
    ("wide_runs", "Runs for a wide", "Penalty runs added for each wide."),
    ("noball_runs", "Runs for a no-ball", "Penalty runs added for each no-ball."),
    ("powerplay_overs", "Powerplay overs", "0 = no powerplay. Cannot be more than the overs per innings."),
    ("points_win", "Points for a win", ""),
    ("points_tie", "Points for a tie", ""),
    ("points_noresult", "Points for no result", ""),
    ("mvp_run_points", "MVP points per run", ""),
    ("mvp_wicket_points", "MVP points per wicket", ""),
    ("mvp_four_points", "MVP points per four", ""),
    ("mvp_six_points", "MVP points per six", ""),
    ("mvp_pom_points", "MVP bonus for Player of the Match", ""),
]
BOOL_FIELDS = [
    ("free_hit_on_noball", "Free hit after a no-ball", "The next legal ball cannot get the batter out (except run out)."),
    ("wide_rebowl", "Wide must be re-bowled", "A wide does not count as one of the legal balls of the over."),
    ("last_man_batting_allowed", "Last man can bat alone", "The innings continues with the last batter and no partner."),
    ("super_over_enabled", "Super over on a tie", ""),
]
RULE_FIELDS = tuple(f for f, _, _ in NUMBER_FIELDS) + tuple(f for f, _, _ in BOOL_FIELDS)

_COMMON = {
    "wide_runs": 1, "noball_runs": 1, "free_hit_on_noball": True, "wide_rebowl": True,
    "last_man_batting_allowed": False, "super_over_enabled": False, "powerplay_overs": 0,
    "points_win": 2, "points_tie": 1, "points_noresult": 1, "max_overs_per_bowler": 2,
    "mvp_run_points": 1, "mvp_wicket_points": 20, "mvp_four_points": 5,
    "mvp_six_points": 10, "mvp_pom_points": 25,
}
PRESETS = {
    "box_6_5": {"label": "Box cricket: 6 overs, 5 players",
                "values": {**_COMMON, "name": "Box 6 overs / 5 players", "overs_per_innings": 6, "players_per_team": 5}},
    "box_8_7": {"label": "Box cricket: 8 overs, 7 players",
                "values": {**_COMMON, "name": "Box 8 overs / 7 players", "overs_per_innings": 8, "players_per_team": 7}},
    "custom": {"label": "Custom (start empty)", "values": {}},
}


def _s(value) -> str:
    """Form values are strings, but code (presets, tests) may pass numbers or None."""
    return norm("" if value is None else str(value))


def _int(value, label, minimum, maximum):
    v = _s(value)
    if not v:
        raise ValidationError(f"{label} is required.")
    try:
        n = int(v)
    except ValueError:
        raise ValidationError(f"{label} must be a whole number.")
    if not minimum <= n <= maximum:
        raise ValidationError(f"{label} must be between {minimum} and {maximum}.")
    return n


def clean_ruleset(data: dict) -> dict:
    """Validate raw form values (strings) and return clean values. Raises ValidationError."""
    name = _s(data.get("name"))
    if not name:
        raise ValidationError("Rule set name is required.")
    if len(name) > 100:
        raise ValidationError("Name must be 100 characters or fewer.")
    out: dict = {"name": name}
    overs = out["overs_per_innings"] = _int(data.get("overs_per_innings"), "Overs per innings", 1, 50)
    players = out["players_per_team"] = _int(data.get("players_per_team"), "Players per team", 2, 15)
    mo = _s(data.get("max_overs_per_bowler"))
    out["max_overs_per_bowler"] = _int(mo, "Max overs per bowler", 1, overs) if mo else None
    out["wide_runs"] = _int(data.get("wide_runs"), "Runs for a wide", 0, 5)
    out["noball_runs"] = _int(data.get("noball_runs"), "Runs for a no-ball", 0, 5)
    out["powerplay_overs"] = _int(data.get("powerplay_overs"), "Powerplay overs", 0, overs)
    out["points_win"] = _int(data.get("points_win"), "Points for a win", 0, 10)
    out["points_tie"] = _int(data.get("points_tie"), "Points for a tie", 0, 10)
    out["points_noresult"] = _int(data.get("points_noresult"), "Points for no result", 0, 10)
    mvp_defaults = {
        "mvp_run_points": 1,
        "mvp_wicket_points": 20,
        "mvp_four_points": 5,
        "mvp_six_points": 10,
        "mvp_pom_points": 25,
    }
    for field, label, _ in NUMBER_FIELDS:
        if field.startswith("mvp_"):
            value = data.get(field)
            out[field] = mvp_defaults[field] if value in (None, "") else _int(value, label, 0, 100)
    for f, _, _ in BOOL_FIELDS:
        raw = data.get(f)
        out[f] = raw is True or str(raw or "").strip().lower() in ("1", "true", "on", "yes")
    if players == 2 and out["max_overs_per_bowler"] and out["max_overs_per_bowler"] * players < overs:
        raise ValidationError(
            f"{players} players bowling at most {out['max_overs_per_bowler']} over(s) each cannot cover "
            f"{overs} overs. Raise the bowler limit or add a player."
        )
    return out


def usage(db, ruleset_id: int) -> dict:
    """total = matches using this rule set; started = those that have begun or finished."""
    total = db.scalar(select(func.count()).select_from(Match).where(Match.ruleset_id == ruleset_id))
    started = db.scalar(
        select(func.count()).select_from(Match).where(
            Match.ruleset_id == ruleset_id, Match.status.not_in(["scheduled", "abandoned"])
        )
    )
    return {"total": total or 0, "started": started or 0}


def list_rulesets(db):
    rows = db.scalars(select(RuleSet).order_by(RuleSet.name)).all()
    return [(r, usage(db, r.id)) for r in rows]


def _name_free(db, name, exclude_id=None):
    stmt = select(RuleSet.id).where(func.lower(RuleSet.name) == name.lower())
    if exclude_id:
        stmt = stmt.where(RuleSet.id != exclude_id)
    if db.scalar(stmt):
        raise ValidationError(f'A rule set named "{name}" already exists.')


def create_ruleset(db, data: dict, user="admin") -> RuleSet:
    clean = clean_ruleset(data)
    _name_free(db, clean["name"])
    rs = RuleSet(**clean)
    db.add(rs)
    db.flush()
    audit.log(db, "ruleset", rs.id, "create", None, audit.snapshot(rs), user)
    db.commit()
    return rs


def update_ruleset(db, ruleset_id: int, data: dict, user="admin") -> RuleSet:
    rs = db.get(RuleSet, ruleset_id)
    if not rs:
        raise ValidationError("Rule set not found.")
    clean = clean_ruleset(data)
    _name_free(db, clean["name"], exclude_id=rs.id)
    changed_rules = [f for f in RULE_FIELDS if getattr(rs, f) != clean[f]]
    u = usage(db, rs.id)
    if changed_rules and u["started"]:
        raise ValidationError(
            f"This rule set was used in {u['started']} match(es) that already started or finished, so its rules "
            "are locked (old results must keep the rules they were played under). "
            "Click Duplicate and edit the copy instead. You can still rename it."
        )
    old = audit.snapshot(rs)
    for k, v in clean.items():
        setattr(rs, k, v)
    db.flush()
    audit.log(db, "ruleset", rs.id, "update", old, audit.snapshot(rs), user)
    db.commit()
    return rs


def duplicate_ruleset(db, ruleset_id: int, user="admin") -> RuleSet:
    rs = db.get(RuleSet, ruleset_id)
    if not rs:
        raise ValidationError("Rule set not found.")
    base = f"{rs.name} (copy)"
    name, n = base, 2
    while db.scalar(select(RuleSet.id).where(func.lower(RuleSet.name) == name.lower())):
        name, n = f"{base} {n}", n + 1
    copy = RuleSet(name=name, **{f: getattr(rs, f) for f in RULE_FIELDS})
    db.add(copy)
    db.flush()
    audit.log(db, "ruleset", copy.id, "create", None, {**audit.snapshot(copy), "copied_from": rs.id}, user)
    db.commit()
    return copy


def delete_ruleset(db, ruleset_id: int, user="admin") -> None:
    rs = db.get(RuleSet, ruleset_id)
    if not rs:
        raise ValidationError("Rule set not found.")
    if usage(db, rs.id)["total"]:
        raise ValidationError("This rule set is used by matches and cannot be deleted.")
    old = audit.snapshot(rs)
    db.delete(rs)
    db.flush()
    audit.log(db, "ruleset", ruleset_id, "delete", old, None, user)
    db.commit()