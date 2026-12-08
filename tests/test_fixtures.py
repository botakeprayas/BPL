"""Rule sets, round-robin fixtures, and match edit/reschedule/cancel (with audit log)."""
from datetime import datetime

import pytest
from sqlalchemy import func, select

from app import services
from app.models import AuditLog, Match
from app.services import ValidationError, fixture_service, match_service
from app.services import ruleset_service as rules


@pytest.fixture()
def db(session):
    return session


def preset(key="box_6_5", **override):
    return {**rules.PRESETS[key]["values"], **override}


def world(db, n=6):
    teams = [services.create_team(db, f"Team {i}") for i in range(1, n + 1)]
    season = services.create_season(db, "BPL 2027", 2027)
    rs = rules.create_ruleset(db, preset())
    return teams, season, rs


def n_matches(db):
    return db.scalar(select(func.count()).select_from(Match))


# ------------------------------------------------------------- rule sets
def test_presets_match_the_requested_box_cricket_formats():
    a, b = rules.PRESETS["box_6_5"]["values"], rules.PRESETS["box_8_7"]["values"]
    assert (a["overs_per_innings"], a["players_per_team"]) == (6, 5)
    assert (b["overs_per_innings"], b["players_per_team"]) == (8, 7)
    assert rules.PRESETS["custom"]["values"] == {}


def test_create_every_rule_is_stored_and_editable(db):
    rs = rules.create_ruleset(db, preset("box_8_7"))
    assert (rs.overs_per_innings, rs.players_per_team, rs.max_overs_per_bowler) == (8, 7, 2)
    assert rs.free_hit_on_noball is True and rs.super_over_enabled is False
    rules.update_ruleset(db, rs.id, preset("box_8_7", name="Custom", overs_per_innings=10, wide_runs=2,
                                           max_overs_per_bowler="", super_over_enabled=True))
    db.refresh(rs)
    assert (rs.name, rs.overs_per_innings, rs.wide_runs, rs.max_overs_per_bowler, rs.super_over_enabled) == \
        ("Custom", 10, 2, None, True)
    assert db.scalars(select(AuditLog).where(AuditLog.entity == "ruleset", AuditLog.action == "update")).one()


def test_ruleset_validation(db):
    rules.create_ruleset(db, preset())
    bad = [
        preset(name="Same", overs_per_innings=""), preset(name="Same", overs_per_innings="abc"),
        preset(name="Same", players_per_team=1), preset(name="Same", powerplay_overs=99),
        preset(name="Same", wide_runs=-1), preset(name=""),
        preset(name="Box 6 overs / 5 players"),                              # duplicate name
        preset(name="Same", players_per_team=2, max_overs_per_bowler=2),     # 2 players x 2 overs cannot cover 6
    ]
    for data in bad:
        with pytest.raises(ValidationError):
            rules.create_ruleset(db, data)


def test_rules_are_locked_once_a_match_using_them_has_started(db):
    teams, season, rs = world(db, 2)
    m = match_service.create_match(db, {"season_id": season.id, "team_a_id": teams[0].id,
                                        "team_b_id": teams[1].id, "ruleset_id": rs.id})
    # upcoming only: editing is allowed
    rules.update_ruleset(db, rs.id, preset(overs_per_innings=7))
    m.status = "live"
    db.commit()
    with pytest.raises(ValidationError, match="locked"):
        rules.update_ruleset(db, rs.id, preset(overs_per_innings=9))
    rules.update_ruleset(db, rs.id, preset(overs_per_innings=7, name="Renamed is fine"))  # same rules, new name
    copy = rules.duplicate_ruleset(db, rs.id)
    assert copy.name.endswith("(copy)") and copy.overs_per_innings == 7 and copy.id != rs.id
    with pytest.raises(ValidationError):
        rules.delete_ruleset(db, rs.id)  # in use
    rules.delete_ruleset(db, copy.id)    # unused copy can go
    assert db.get(type(copy), copy.id) is None


# ---------------------------------------------------------- round robin
def test_six_teams_generate_15_matches_and_nobody_plays_themselves(db):
    teams, season, rs = world(db)
    planned = fixture_service.plan_fixtures(db, season.id, [t.id for t in teams])
    assert len(planned) == 15 == 6 * 5 // 2
    created, skipped = fixture_service.create_fixtures(db, season.id, rs.id, planned, "Ground 1")
    assert (created, skipped) == (15, 0) and n_matches(db) == 15
    ms = db.scalars(select(Match)).all()
    assert all(m.team_a_id != m.team_b_id and m.status == "scheduled" and m.stage == "league" for m in ms)
    assert all(m.venue == "Ground 1" and m.ruleset_id == rs.id for m in ms)
    plays = {t.id: 0 for t in teams}
    for m in ms:
        plays[m.team_a_id] += 1
        plays[m.team_b_id] += 1
    assert set(plays.values()) == {5}
    assert len({frozenset((m.team_a_id, m.team_b_id)) for m in ms}) == 15
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.entity == "match")) == 15


def test_generating_twice_does_not_duplicate(db):
    teams, season, rs = world(db)
    ids = [t.id for t in teams]
    fixture_service.create_fixtures(db, season.id, rs.id, fixture_service.plan_fixtures(db, season.id, ids))
    again = fixture_service.plan_fixtures(db, season.id, ids)
    assert all(p.skip for p in again)
    assert fixture_service.create_fixtures(db, season.id, rs.id, again) == (0, 15)
    assert n_matches(db) == 15


def test_home_and_away_adds_only_the_missing_second_leg(db):
    teams, season, rs = world(db, 4)
    ids = [t.id for t in teams]
    fixture_service.create_fixtures(db, season.id, rs.id, fixture_service.plan_fixtures(db, season.id, ids))
    assert n_matches(db) == 6
    both = fixture_service.plan_fixtures(db, season.id, ids, legs=2)
    assert len(both) == 12 and sum(p.skip for p in both) == 6
    fixture_service.create_fixtures(db, season.id, rs.id, both)
    assert n_matches(db) == 12


def test_groups_only_play_inside_their_own_group(db):
    teams, season, rs = world(db)
    groups = {t.id: ("A" if i < 3 else "B") for i, t in enumerate(teams)}
    planned = fixture_service.plan_fixtures(db, season.id, [t.id for t in teams], groups=groups)
    assert len(planned) == 6  # 3 + 3
    for p in planned:
        assert groups[p.team_a_id] == groups[p.team_b_id] == p.group_name
    fixture_service.create_fixtures(db, season.id, rs.id, planned)
    assert {m.group_name for m in db.scalars(select(Match))} == {"A", "B"}


def test_group_mistakes_are_rejected(db):
    teams, season, rs = world(db, 4)
    ids = [t.id for t in teams]
    with pytest.raises(ValidationError, match="Choose a group"):
        fixture_service.plan_fixtures(db, season.id, ids, groups={ids[0]: "A", ids[1]: "A", ids[2]: "B"})
    with pytest.raises(ValidationError, match="at least 2 teams"):
        fixture_service.plan_fixtures(db, season.id, ids, groups={ids[0]: "A", ids[1]: "A", ids[2]: "A", ids[3]: "B"})


def test_generator_input_checks(db):
    teams, season, rs = world(db, 3)
    ids = [t.id for t in teams]
    with pytest.raises(ValidationError):
        fixture_service.plan_fixtures(db, season.id, ids[:1])
    with pytest.raises(ValidationError):
        fixture_service.plan_fixtures(db, 9999, ids)
    with pytest.raises(ValidationError):
        fixture_service.plan_fixtures(db, season.id, ids, legs=3)
    services.set_team_active(db, ids[0], False)
    with pytest.raises(ValidationError, match="inactive"):
        fixture_service.plan_fixtures(db, season.id, ids)
    services.set_season_status(db, season.id, "completed")
    with pytest.raises(ValidationError, match="completed"):
        fixture_service.plan_fixtures(db, season.id, ids[1:])


def test_times_are_spread_over_days(db):
    teams, season, rs = world(db)
    planned = fixture_service.plan_fixtures(
        db, season.id, [t.id for t in teams], start_at=datetime(2027, 1, 10, 18, 0),
        interval_minutes=30, matches_per_day=4)
    times = [p.scheduled_at for p in planned]
    assert times[:4] == [datetime(2027, 1, 10, 18, 0), datetime(2027, 1, 10, 18, 30),
                         datetime(2027, 1, 10, 19, 0), datetime(2027, 1, 10, 19, 30)]
    assert times[4] == datetime(2027, 1, 11, 18, 0) and len(set(times)) == 15
    fixture_service.create_fixtures(db, season.id, rs.id, planned)
    assert db.scalars(select(Match).order_by(Match.scheduled_at)).first().scheduled_at == times[0]


# --------------------------------------------- create / edit / reschedule / cancel
def one_match(db, when="2027-01-10T18:00"):
    teams, season, rs = world(db, 3)
    m = match_service.create_match(db, {"season_id": season.id, "team_a_id": teams[0].id, "team_b_id": teams[1].id,
                                        "ruleset_id": rs.id, "venue": "Ground 1", "scheduled_at": when})
    return m, teams, season, rs


def test_create_match_validations(db):
    m, teams, season, rs = one_match(db)
    base = {"season_id": season.id, "team_a_id": teams[0].id, "team_b_id": teams[1].id, "ruleset_id": rs.id}
    with pytest.raises(ValidationError, match="cannot play itself"):
        match_service.create_match(db, {**base, "team_b_id": teams[0].id})
    with pytest.raises(ValidationError, match="already has a match"):  # Team 1 is busy at 18:00
        match_service.create_match(db, {**base, "team_b_id": teams[2].id, "scheduled_at": "2027-01-10T18:00"})
    with pytest.raises(ValidationError):
        match_service.create_match(db, {**base, "scheduled_at": "not a date"})
    with pytest.raises(ValidationError):
        match_service.create_match(db, {**base, "ruleset_id": 999})
    with pytest.raises(ValidationError):
        match_service.create_match(db, {**base, "stage": "grand-slam"})
    ok = match_service.create_match(db, {**base, "team_b_id": teams[2].id, "scheduled_at": "2027-01-10T19:00"})
    assert ok.status == "scheduled"


def test_reschedule_is_audit_logged_with_old_and_new_time_and_reason(db):
    m, *_ = one_match(db)
    match_service.reschedule_match(db, m.id, "2027-02-01T10:30", "Rain forecast")
    db.refresh(m)
    assert m.scheduled_at == datetime(2027, 2, 1, 10, 30)
    row = db.scalars(select(AuditLog).where(AuditLog.entity == "match", AuditLog.action == "reschedule")).one()
    assert row.old_json["scheduled_at"].startswith("2027-01-10T18:00")
    assert row.new_json["scheduled_at"].startswith("2027-02-01T10:30") and row.new_json["reason"] == "Rain forecast"
    assert row.user_name == "admin"
    hist = match_service.match_history(db, m.id)
    assert hist[0]["action"] == "reschedule" and hist[0]["reason"] == "Rain forecast"
    assert any(field == "scheduled_at" for field, _, _ in hist[0]["changes"])
    with pytest.raises(ValidationError, match="already the match time"):
        match_service.reschedule_match(db, m.id, "2027-02-01T10:30")
    with pytest.raises(ValidationError):
        match_service.reschedule_match(db, m.id, "")


def test_edit_changes_are_logged_and_noop_edit_is_not(db):
    m, teams, season, rs = one_match(db)
    data = {"team_a_id": teams[0].id, "team_b_id": teams[1].id, "ruleset_id": rs.id, "venue": "Ground 1",
            "scheduled_at": "2027-01-10T18:00", "stage": "league", "group_name": ""}
    match_service.update_match(db, m.id, data)
    assert not db.scalars(select(AuditLog).where(AuditLog.action == "update", AuditLog.entity == "match")).all()
    match_service.update_match(db, m.id, {**data, "venue": "Ground 2", "team_b_id": teams[2].id})
    db.refresh(m)
    assert (m.venue, m.team_b_id) == ("Ground 2", teams[2].id)
    assert db.scalars(select(AuditLog).where(AuditLog.action == "update", AuditLog.entity == "match")).one()


def test_cancel_and_reinstate(db):
    m, *_ = one_match(db)
    match_service.cancel_match(db, m.id, "Ground unavailable")
    db.refresh(m)
    assert (m.status, m.result_type, m.margin_text) == ("abandoned", "abandoned", "Ground unavailable")
    assert match_service.status_badge(m.status) == ("Cancelled", "cancelled")
    with pytest.raises(ValidationError, match="cancelled"):
        match_service.reschedule_match(db, m.id, "2027-03-01T10:00")
    match_service.reinstate_match(db, m.id)
    db.refresh(m)
    assert (m.status, m.result_type) == ("scheduled", None)
    assert [h["action"] for h in match_service.match_history(db, m.id)][:2] == ["reinstate", "cancel"]


def test_started_matches_cannot_be_edited_or_cancelled(db):
    m, *_ = one_match(db)
    m.status = "live"
    db.commit()
    with pytest.raises(ValidationError, match="not started"):
        match_service.reschedule_match(db, m.id, "2027-03-01T10:00")
    with pytest.raises(ValidationError, match="not started"):
        match_service.cancel_match(db, m.id)


def test_status_badges_and_counts(db):
    assert [match_service.status_badge(s)[0] for s in ("scheduled", "live", "completed", "abandoned")] == \
        ["Upcoming", "Live", "Completed", "Cancelled"]
    m, teams, season, rs = one_match(db)
    counts = match_service.group_counts(db, season.id)
    assert counts == {"upcoming": 1, "live": 0, "completed": 0, "cancelled": 0, "all": 1}
    assert [x.id for x in match_service.list_matches(db, season.id, "upcoming")] == [m.id]
    assert match_service.list_matches(db, season.id, "live") == []