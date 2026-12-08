"""Generate round-robin fixtures for chosen teams in a season (optionally split into groups)."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select

from app.models import Match, RuleSet, Season, Team
from app.services import audit
from app.services.common import norm
from app.services.errors import ValidationError
from app.services.fixtures import round_robin_rounds
from app.services.match_service import check_team_conflict


@dataclass
class PlannedMatch:
    team_a_id: int
    team_b_id: int
    group_name: str | None
    round_no: int
    scheduled_at: datetime | None = None
    skip: bool = False  # True = this pairing already has a match in the season


def plan_fixtures(db, season_id, team_ids, groups=None, legs=1, start_at=None,
                  interval_minutes=None, matches_per_day=None) -> list[PlannedMatch]:
    """Builds the list of matches WITHOUT saving anything (used for the preview).

    groups: {team_id: "A"} or None. With groups, every team plays only the teams in its own group.
    Times: matches are spread one after another from start_at, `interval_minutes` apart; with
    `matches_per_day` the schedule moves to the next day (same start time) after that many matches."""
    season = db.get(Season, season_id)
    if not season:
        raise ValidationError("Season not found.")
    if season.status == "completed":
        raise ValidationError(f"Season '{season.name}' is completed. Change its status before adding matches.")
    team_ids = list(dict.fromkeys(team_ids))
    if len(team_ids) < 2:
        raise ValidationError("Select at least 2 teams.")
    teams = {t.id: t for t in db.scalars(select(Team).where(Team.id.in_(team_ids)))}
    for tid in team_ids:
        if tid not in teams:
            raise ValidationError("A selected team was not found.")
        if not teams[tid].is_active:
            raise ValidationError(f"Team '{teams[tid].name}' is inactive.")
    if legs not in (1, 2):
        raise ValidationError("Choose 1 or 2 rounds (single or home-and-away).")

    buckets: dict[str | None, list[int]] = {}
    if groups:
        for tid in team_ids:
            g = norm(groups.get(tid, ""))
            if not g:
                raise ValidationError(f"Choose a group for {teams[tid].name}.")
            buckets.setdefault(g, []).append(tid)
        for g, ids in buckets.items():
            if len(ids) < 2:
                raise ValidationError(f"Group {g} needs at least 2 teams.")
    else:
        buckets[None] = team_ids

    order = sorted(buckets, key=lambda g: (g is None, g or ""))
    per_group = {g: round_robin_rounds(buckets[g], legs) for g in order}
    planned: list[PlannedMatch] = []
    for r in range(max(len(x) for x in per_group.values())):
        for g in order:  # round 1 of every group, then round 2 of every group, ...
            if r < len(per_group[g]):
                planned.extend(PlannedMatch(a, b, g, r + 1) for a, b in per_group[g][r])

    # pairs that already have a (non-cancelled) league match in this season are skipped,
    # so pressing "generate" twice never doubles the fixtures
    existing = Counter(
        frozenset((a, b)) for a, b in db.execute(
            select(Match.team_a_id, Match.team_b_id).where(
                Match.season_id == season_id, Match.stage == "league", Match.status != "abandoned")
        ).all()
    )
    for pm in planned:
        key = frozenset((pm.team_a_id, pm.team_b_id))
        if existing[key] > 0:
            existing[key] -= 1
            pm.skip = True

    if start_at is not None:
        step = interval_minutes if interval_minutes is not None else 30
        if not 1 <= step <= 1440:
            raise ValidationError("Minutes between matches must be between 1 and 1440.")
        if matches_per_day is not None and matches_per_day < 1:
            raise ValidationError("Matches per day must be at least 1.")
        for i, pm in enumerate([p for p in planned if not p.skip]):
            day, slot = divmod(i, matches_per_day) if matches_per_day else (0, i)
            pm.scheduled_at = start_at + timedelta(days=day, minutes=slot * step)
    return planned


def create_fixtures(db, season_id, ruleset_id, planned: list[PlannedMatch], venue="", user="admin"):
    """Saves every non-skipped planned match in ONE transaction. Returns (created, skipped)."""
    if not db.get(RuleSet, ruleset_id):
        raise ValidationError("Choose a rule set.")
    venue = norm(venue)[:200] or None
    created = 0
    try:
        for pm in planned:
            if pm.skip:
                continue
            check_team_conflict(db, [pm.team_a_id, pm.team_b_id], pm.scheduled_at)
            m = Match(season_id=season_id, team_a_id=pm.team_a_id, team_b_id=pm.team_b_id,
                      ruleset_id=ruleset_id, venue=venue, scheduled_at=pm.scheduled_at, stage="league",
                      status="scheduled", group_name=pm.group_name, round_no=pm.round_no)
            db.add(m)
            db.flush()
            audit.log(db, "match", m.id, "create", None, {**audit.snapshot(m), "source": "round_robin"}, user)
            created += 1
        db.commit()
    except Exception:
        db.rollback()
        raise
    return created, sum(1 for pm in planned if pm.skip)