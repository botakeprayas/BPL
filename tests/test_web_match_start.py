"""Acceptance: start a match end to end through the pages and land on the scoring screen."""
from sqlalchemy import select

from app import services
from app.config import get_settings
from app.models import Innings, Match
from app.services import match_service
from app.services import ruleset_service as rules


def login(client):
    client.post("/login", data={"pin": get_settings().admin_pin})


def setup(session, squad=7):
    season = services.create_season(session, "BPL 2027", 2027)
    ta, tb = services.create_team(session, "Alpha"), services.create_team(session, "Bravo")
    rs = rules.create_ruleset(session, rules.PRESETS["box_6_5"]["values"])
    ids = {ta.id: [], tb.id: []}
    for team, tag in ((ta, "A"), (tb, "B")):
        for i in range(1, squad + 1):
            p = services.create_player(session, {"first_name": f"{tag}Player{i}", "last_name": "X"})
            services.assign_player(session, p.id, team.id, season.id, jersey_no=i)
            ids[team.id].append(p.id)
    m = match_service.create_match(session, {"season_id": season.id, "team_a_id": ta.id, "team_b_id": tb.id, "ruleset_id": rs.id})
    return m, ta, tb, ids


def test_pages_require_login(client, session):
    m, *_ = setup(session)
    for path in (f"/matches/{m.id}/start", f"/matches/{m.id}/start/squads", f"/matches/{m.id}/start/toss",
                 f"/matches/{m.id}/start/openers", f"/matches/{m.id}/score"):
        r = client.get(path)
        assert r.status_code == 303 and r.headers["location"] == "/login", path


def test_acceptance_start_a_match_end_to_end(client, session):
    login(client)
    m, ta, tb, ids = setup(session)

    r = client.get(f"/matches/{m.id}/start")                       # entry point sends you to step 1
    assert r.status_code == 303 and r.headers["location"] == f"/matches/{m.id}/start/squads"
    page = client.get(f"/matches/{m.id}/start/squads")
    assert page.status_code == 200 and "Select the playing XI" in page.text and "exactly <b>5</b>" in page.text
    assert client.get(f"/matches/{m.id}/start/toss").headers["location"] == f"/matches/{m.id}/start/squads"  # too early

    short = {f"xi_{ta.id}": ids[ta.id][:4], f"xi_{tb.id}": ids[tb.id][:5]}
    bad = client.post(f"/matches/{m.id}/start/squads", data=short)
    assert bad.status_code == 400 and "exactly 5" in bad.text

    full = {f"xi_{ta.id}": ids[ta.id][:5], f"xi_{tb.id}": ids[tb.id][:5]}
    ok = client.post(f"/matches/{m.id}/start/squads", data=full)
    assert ok.status_code == 303 and ok.headers["location"] == f"/matches/{m.id}/start/toss"

    toss = client.get(f"/matches/{m.id}/start/toss")
    assert toss.status_code == 200 and "Who won the toss" in toss.text
    assert client.post(f"/matches/{m.id}/start/toss", data={"winner": ta.id}).status_code == 400  # no decision
    r = client.post(f"/matches/{m.id}/start/toss", data={"winner": tb.id, "decision": "field"})
    assert r.status_code == 303 and r.headers["location"] == f"/matches/{m.id}/start/openers"
    session.refresh(m)
    inn = session.scalars(select(Innings).where(Innings.match_id == m.id)).one()
    assert m.status == "toss" and (inn.batting_team_id, inn.bowling_team_id) == (ta.id, tb.id)  # Bravo won, bowl first

    openers = client.get(f"/matches/{m.id}/start/openers")
    assert openers.status_code == 200 and "Alpha</b> bat" in openers.text and "APlayer1 X" in openers.text
    wrong = client.post(f"/matches/{m.id}/start/openers", data={"striker_id": ids[ta.id][0], "non_striker_id": ids[ta.id][0], "bowler_id": ids[tb.id][0]})
    assert wrong.status_code == 400 and "two different" in wrong.text

    go = client.post(f"/matches/{m.id}/start/openers", data={"striker_id": ids[ta.id][0], "non_striker_id": ids[ta.id][1], "bowler_id": ids[tb.id][0]})
    assert go.status_code == 303 and go.headers["location"] == f"/matches/{m.id}/score"
    session.refresh(m)
    assert m.status == "live"

    score = client.get(f"/matches/{m.id}/score")
    assert score.status_code == 200 and "0/0" in score.text
    assert "APlayer1 X" in score.text and "APlayer2 X" in score.text and "BPlayer1 X" in score.text
    assert 'value="run:4"' in score.text and "Wicket" in score.text and "Undo" in score.text
    # once live, the wizard sends you straight back to the scoring screen
    assert client.get(f"/matches/{m.id}/start").headers["location"] == f"/matches/{m.id}/score"
    assert client.get(f"/matches/{m.id}/start/openers").headers["location"] == f"/matches/{m.id}/score"
    assert client.post(f"/matches/{m.id}/start/squads", data=full).status_code == 303


def test_add_last_minute_player_keeps_your_ticks_and_creates_new_players(client, session):
    login(client)
    m, ta, tb, ids = setup(session)
    outsider = services.create_player(session, {"first_name": "Zed", "last_name": "Outsider"})
    form = {f"xi_{ta.id}": ids[ta.id][:3], f"xi_{tb.id}": ids[tb.id][:2], "team_id": ta.id, "player_id": outsider.id}
    r = client.post(f"/matches/{m.id}/start/add-player", data=form)
    assert r.status_code == 200 and "Zed Outsider added" in r.text and "last-minute" in r.text
    assert r.text.count("checked") >= 5                       # the 3 + 2 ticks survived the page reload

    r = client.post(f"/matches/{m.id}/start/add-player", data={**form, "player_id": "", "first_name": "Ravi", "last_name": "Kale"})
    assert r.status_code == 200 and "Ravi Kale added" in r.text
    dup = client.post(f"/matches/{m.id}/start/add-player", data={**form, "team_id": tb.id, "player_id": "", "first_name": "Ravi", "last_name": "Kale"})
    assert dup.status_code == 409 and "different person" in dup.text and "confirm_duplicate" in dup.text
    err = client.post(f"/matches/{m.id}/start/add-player", data={**form, "player_id": ""})
    assert err.status_code == 400 and "Choose a player" in err.text


def test_finished_or_cancelled_matches_cannot_be_started(client, session):
    login(client)
    m, ta, tb, ids = setup(session)
    match_service.cancel_match(session, m.id, "Rain")
    r = client.get(f"/matches/{m.id}/start")
    assert r.status_code == 303 and r.headers["location"] == f"/matches/{m.id}"
    assert client.get(f"/matches/{m.id}/start/squads").status_code == 303
    assert client.get("/matches/99999/start").headers["location"] == "/matches"