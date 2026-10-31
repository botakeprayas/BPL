"""Master-data services: teams, players, seasons, memberships (Phase 2 logic on the Phase 1 schema)."""
from datetime import date, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import models, services
from app.models import AuditLog, TeamMembership
from app.services import DuplicateWarning, ValidationError


@pytest.fixture()
def db(session):
    return session


def mk_player(db, first="Rahul", last="Patil", **kw):
    return services.create_player(db, {"first_name": first, "last_name": last, "age_note": "24", **kw})


def audit_rows(db, entity, action):
    return db.scalars(select(AuditLog).where(AuditLog.entity == entity, AuditLog.action == action)).all()


# ---------------------------------------------------------------- teams
def test_duplicate_team_name_rejected_case_insensitive(db):
    services.create_team(db, "Thunder XI")
    with pytest.raises(ValidationError):
        services.create_team(db, "  thunder xi ")


def test_team_edit_and_deactivate_keep_row(db):
    t = services.create_team(db, "Strikers", "STK", "#112233")
    services.update_team(db, t.id, "Strikers CC", "STK", "#112233")
    services.set_team_active(db, t.id, False)
    assert db.get(models.Team, t.id).is_active is False
    assert len(audit_rows(db, "team", "deactivate")) == 1


# -------------------------------------------------------------- players
def test_dob_sanity(db):
    with pytest.raises(ValidationError):
        mk_player(db, "A", "B", date_of_birth=date.today() + timedelta(days=1))
    with pytest.raises(ValidationError):
        mk_player(db, "C", "D", date_of_birth=date.today() - timedelta(days=365 * 3))
    with pytest.raises(ValidationError):
        services.create_player(db, {"first_name": "E", "age_note": "200"})


def test_duplicate_player_warns_then_allows_with_force(db):
    mk_player(db)
    with pytest.raises(DuplicateWarning):
        mk_player(db)
    second = services.create_player(db, {"first_name": "Rahul", "last_name": "Patil"}, force=True)
    assert second.id is not None


def test_edit_player_age_writes_audit_with_old_and_new(db):
    p = mk_player(db)
    services.update_player(db, p.id, {"first_name": "Rahul", "last_name": "Patil", "age_note": "25"})
    row = audit_rows(db, "player", "update")[0]
    assert row.old_json["age_note"] == "24"  # stored as real JSON (dict), not a JSON string
    assert row.new_json["age_note"] == "25"
    assert row.user_name == "admin"
    assert len(audit_rows(db, "player", "create")) == 1


def test_player_search_and_filter(db):
    mk_player(db, "Amit", "Kale", role="bowler")
    mk_player(db, "Sagar", "More", role="batter")
    assert [p.first_name for p in services.list_players(db, q="amit kale")] == ["Amit"]
    assert [p.first_name for p in services.list_players(db, role="batter")] == ["Sagar"]


def test_player_with_no_last_name_works(db):
    p = services.create_player(db, {"first_name": "Bunty"})
    assert p.full_name == "Bunty"
    assert [x.first_name for x in services.list_players(db, q="bunty")] == ["Bunty"]


def test_styles_must_match_allowed_values(db):
    """The database only accepts fixed values; the service must reject anything else politely."""
    for bad in ({"role": "Bowler"}, {"batting_style": "lefty"}, {"bowling_style": "Right-arm fast"}):
        with pytest.raises(ValidationError):
            services.create_player(db, {"first_name": "X", "last_name": "Y", **bad})
    ok = services.create_player(
        db,
        {"first_name": "Z", "last_name": "Y", "role": "all_rounder",
         "batting_style": "left_hand", "bowling_style": "right_arm_spin"},
    )
    assert (ok.role, ok.batting_style, ok.bowling_style) == ("all_rounder", "left_hand", "right_arm_spin")


# ------------------------------------------------- memberships / transfer
def setup_world(db):
    a, b = services.create_team(db, "Thunder XI"), services.create_team(db, "Strikers CC")
    s4, s5 = services.create_season(db, "BPL Season 4", 2025), services.create_season(db, "BPL Season 5", 2026)
    return a, b, s4, s5, mk_player(db)


def test_transfer_keeps_old_membership_and_old_season_team(db):
    a, b, s4, s5, p = setup_world(db)
    m4 = services.assign_player(db, p.id, a.id, s4.id, 7, date(2025, 1, 1))
    m5 = services.assign_player(db, p.id, a.id, s5.id, 7, date(2026, 1, 1))
    new = services.transfer_player(db, p.id, b.id, s5.id, date(2026, 3, 1))

    assert len(services.player_history(db, p.id)) == 3
    assert (m4.team_id, m4.left_on) == (a.id, None)  # old season untouched
    assert (m5.team_id, m5.left_on) == (a.id, date(2026, 3, 1))  # old stint closed, not deleted
    assert (new.team_id, new.left_on) == (b.id, None)
    assert len(audit_rows(db, "membership", "transfer")) == 1


def test_one_active_team_per_season_service_and_db_level(db):
    a, b, s4, s5, p = setup_world(db)
    services.assign_player(db, p.id, a.id, s5.id)
    with pytest.raises(ValidationError):
        services.assign_player(db, p.id, b.id, s5.id)
    db.add(TeamMembership(player_id=p.id, team_id=b.id, season_id=s5.id, joined_on=date.today()))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_transfer_validations(db):
    a, b, s4, s5, p = setup_world(db)
    with pytest.raises(ValidationError):  # not assigned yet
        services.transfer_player(db, p.id, b.id, s5.id)
    services.assign_player(db, p.id, a.id, s5.id, joined_on=date(2026, 2, 1))
    with pytest.raises(ValidationError):  # same team
        services.transfer_player(db, p.id, a.id, s5.id)
    with pytest.raises(ValidationError):  # before joining
        services.transfer_player(db, p.id, b.id, s5.id, date(2026, 1, 1))


def test_captain_unique_and_jersey_unique(db):
    a, b, s4, s5, p = setup_world(db)
    q = mk_player(db, "Amit", "Kale")
    m1 = services.assign_player(db, p.id, a.id, s5.id, 10)
    m2 = services.assign_player(db, q.id, a.id, s5.id, 11)
    with pytest.raises(ValidationError):
        services.assign_player(db, mk_player(db, "Sunil", "Jadhav").id, a.id, s5.id, 10)
    services.set_roles(db, m1.id, 10, "captain")
    services.set_roles(db, m2.id, 11, "captain")
    db.refresh(m1)
    assert (m1.is_captain, m2.is_captain) == (False, True)


def test_membership_relationships_load(db):
    a, b, s4, s5, p = setup_world(db)
    services.assign_player(db, p.id, a.id, s5.id, 7)
    (m,) = services.player_history(db, p.id)
    assert (m.team.name, m.season.name, m.player.full_name) == ("Thunder XI", "BPL Season 5", "Rahul Patil")