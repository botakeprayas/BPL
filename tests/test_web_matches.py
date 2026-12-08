"""Acceptance: create a season, pick 6 teams, generate fixtures, edit a match time (all through the web pages)."""
from datetime import datetime

from sqlalchemy import func, select

from app import services
from app.config import get_settings
from app.models import AuditLog, Match, RuleSet
from app.services import ruleset_service as rules


def login(client):
    client.post("/login", data={"pin": get_settings().admin_pin})


def n_matches(session):
    return session.scalar(select(func.count()).select_from(Match))


def test_pages_require_login(client):
    for path in ("/matches", "/matches/new", "/matches/generate", "/rulesets", "/rulesets/new"):
        r = client.get(path)
        assert r.status_code == 303 and r.headers["location"] == "/login", path


def test_acceptance_season_6_teams_generate_fixtures_and_edit_a_match_time(client, session):
    login(client)
    assert client.post("/seasons", data={"name": "BPL 2027", "year": "2027"}).status_code == 303
    season = services.list_seasons(session)[0]
    teams = [services.create_team(session, f"Team {i}") for i in range(1, 7)]
    rs = rules.create_ruleset(session, rules.PRESETS["box_6_5"]["values"])

    form = {"season_id": season.id, "ruleset_id": rs.id, "legs": "1", "group_mode": "none",
            "start_at": "2027-01-10T18:00", "interval_minutes": "30", "matches_per_day": "3",
            "venue": "Botakewadi Ground", "team_ids": [t.id for t in teams]}
    page = client.get("/matches/generate")
    assert page.status_code == 200 and "Generate round-robin fixtures" in page.text

    preview = client.post("/matches/generate", data={**form, "action": "preview"})
    assert preview.status_code == 200 and "15 match(es) to create" in preview.text
    assert n_matches(session) == 0  # preview saves nothing

    saved = client.post("/matches/generate", data={**form, "action": "save"})
    assert saved.status_code == 303 and saved.headers["location"] == f"/matches?season_id={season.id}"
    assert n_matches(session) == 15

    listing = client.get(f"/matches?season_id={season.id}")
    assert listing.status_code == 200 and "Upcoming (15)" in listing.text and "All (15)" in listing.text
    assert listing.text.count("badge b-upcoming") == 15

    again = client.post("/matches/generate", data={**form, "action": "save"})
    assert again.status_code == 303 and n_matches(session) == 15  # no duplicates

    m = session.scalars(select(Match).order_by(Match.scheduled_at, Match.id)).first()
    detail = client.get(f"/matches/{m.id}")
    assert detail.status_code == 200 and "Botakewadi Ground" in detail.text and "Box 6 overs / 5 players" in detail.text
    r = client.post(f"/matches/{m.id}/reschedule", data={"scheduled_at": "2027-02-01T10:30", "reason": "Rain forecast"})
    assert r.status_code == 303
    session.refresh(m)
    assert m.scheduled_at == datetime(2027, 2, 1, 10, 30)
    detail = client.get(f"/matches/{m.id}")
    assert "01 Feb 2027, 10:30 AM" in detail.text and "Rain forecast" in detail.text and "reschedule" in detail.text
    assert session.scalars(select(AuditLog).where(AuditLog.entity == "match", AuditLog.action == "reschedule")).one()


def test_generate_with_groups_and_errors_through_the_page(client, session):
    login(client)
    season = services.create_season(session, "BPL 2027", 2027)
    teams = [services.create_team(session, f"Team {i}") for i in range(1, 5)]
    rs = rules.create_ruleset(session, rules.PRESETS["box_8_7"]["values"])
    form = {"season_id": season.id, "ruleset_id": rs.id, "legs": "1", "group_mode": "groups", "action": "save",
            "team_ids": [t.id for t in teams], f"group_{teams[0].id}": "A", f"group_{teams[1].id}": "A",
            f"group_{teams[2].id}": "B", f"group_{teams[3].id}": "B"}
    assert client.post("/matches/generate", data=form).status_code == 303
    assert n_matches(session) == 2
    bad = client.post("/matches/generate", data={**form, "team_ids": [teams[0].id]})
    assert bad.status_code == 400 and "at least 2 teams" in bad.text
    bad = client.post("/matches/generate", data={"season_id": season.id, "action": "save"})
    assert bad.status_code == 400


def test_create_edit_cancel_and_reinstate_a_match(client, session):
    login(client)
    season = services.create_season(session, "BPL 2027", 2027)
    a, b = services.create_team(session, "Alpha"), services.create_team(session, "Bravo")
    rs = rules.create_ruleset(session, rules.PRESETS["box_6_5"]["values"])
    form = {"season_id": season.id, "team_a_id": a.id, "team_b_id": b.id, "ruleset_id": rs.id, "stage": "league",
            "venue": "Ground 1", "scheduled_at": "2027-01-10T18:00", "group_name": ""}
    bad = client.post("/matches/new", data={**form, "team_b_id": a.id})
    assert bad.status_code == 400 and "cannot play itself" in bad.text
    assert client.post("/matches/new", data=form).status_code == 303
    m = session.scalars(select(Match)).one()
    assert client.get(f"/matches/{m.id}/edit").status_code == 200
    assert client.post(f"/matches/{m.id}/edit", data={**form, "venue": "Ground 9"}).status_code == 303
    session.refresh(m)
    assert m.venue == "Ground 9"
    assert client.post(f"/matches/{m.id}/cancel", data={"reason": "Rain"}).status_code == 303
    page = client.get(f"/matches?season_id={season.id}&status=cancelled")
    assert "Cancelled (1)" in page.text and "badge b-cancelled" in page.text
    assert "Reinstate match" in client.get(f"/matches/{m.id}").text
    assert client.post(f"/matches/{m.id}/reinstate").status_code == 303
    session.refresh(m)
    assert m.status == "scheduled"
    assert client.get("/matches/99999").status_code == 303  # unknown match -> back to the list


def test_ruleset_pages_presets_and_editing(client, session):
    login(client)
    html = client.get("/rulesets/new?preset=box_8_7").text
    assert 'value="8"' in html and 'value="7"' in html and "Box 8 overs / 7 players" in html
    html = client.get("/rulesets/new?preset=box_6_5").text
    assert 'value="6"' in html and 'value="5"' in html
    assert 'value=""' in client.get("/rulesets/new?preset=custom").text

    form = {"name": "My rules", "overs_per_innings": "5", "players_per_team": "6", "max_overs_per_bowler": "1",
            "wide_runs": "2", "noball_runs": "1", "powerplay_overs": "1", "points_win": "3", "points_tie": "1",
            "points_noresult": "1", "free_hit_on_noball": "1"}
    assert client.post("/rulesets/new", data=form).status_code == 303
    rs = session.scalars(select(RuleSet).where(RuleSet.name == "My rules")).one()
    assert (rs.overs_per_innings, rs.wide_runs, rs.free_hit_on_noball, rs.super_over_enabled) == (5, 2, True, False)
    dup = client.post("/rulesets/new", data=form)
    assert dup.status_code == 400 and "already exists" in dup.text
    assert client.post(f"/rulesets/{rs.id}/edit", data={**form, "overs_per_innings": "6"}).status_code == 303
    session.refresh(rs)
    assert rs.overs_per_innings == 6
    page = client.get("/rulesets")
    assert page.status_code == 200 and "My rules" in page.text
    assert client.post(f"/rulesets/{rs.id}/duplicate").status_code == 303
    assert session.scalar(select(func.count()).select_from(RuleSet)) == 2