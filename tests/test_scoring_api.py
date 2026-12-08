"""Scorer screens and actions, driven through the real HTTP endpoints (HTMX requests)."""
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import services
from app.config import get_settings
from app.main import app
from app.models import AuditLog, Ball, Innings, Match, MatchPlayer, Player, ScorerLock, ScoringRequest
from app.services import match_service, scorer_lock, scoring_service, start_service
from app.services import ruleset_service as rules
from app.services.scoring_engine import Rules, ScoringError

HX = {"HX-Request": "true"}


# ------------------------------------------------------------------ helpers
def live_match(session, overs=6, max_bowler=2, super_over=False):
    """Alpha (A1-A6) v Bravo (B1-B6), 5 a side, toss won by Alpha who bat; match is LIVE with openers chosen."""
    season = services.create_season(session, "BPL 2027", 2027)
    ta, tb = services.create_team(session, "Alpha"), services.create_team(session, "Bravo")
    rs = rules.create_ruleset(session, {**rules.PRESETS["box_6_5"]["values"], "name": f"{overs} overs",
                                        "overs_per_innings": overs, "max_overs_per_bowler": max_bowler,
                                        "super_over_enabled": super_over})
    ids = {ta.id: [], tb.id: []}
    for team, tag in ((ta, "A"), (tb, "B")):
        for i in range(1, 7):
            p = services.create_player(session, {"first_name": f"{tag}{i}", "last_name": "Player"})
            services.assign_player(session, p.id, team.id, season.id, jersey_no=i)
            ids[team.id].append(p.id)
    m = match_service.create_match(session, {"season_id": season.id, "team_a_id": ta.id, "team_b_id": tb.id,
                                             "ruleset_id": rs.id})
    start_service.save_playing_xis(session, m.id, {ta.id: ids[ta.id][:5], tb.id: ids[tb.id][:5]})
    start_service.record_toss(session, m.id, ta.id, "bat")
    start_service.start_play(session, m.id, ids[ta.id][0], ids[ta.id][1], ids[tb.id][0])
    return m, ta, tb, ids


def login(client):
    assert client.post("/login", data={"pin": get_settings().admin_pin}).status_code == 303


def url(m, tail=""):
    return f"/matches/{m.id}/score{tail}"


def rid_of(html):
    return re.search(r'name="rid" value="([0-9a-f]{32})"', html).group(1)


def hid(html, name):
    found = re.search(rf'name="{name}" value="(\d+)"', html)
    return found.group(1) if found else ""


def prompt(client, m):
    """Open the scorer screen and answer the forced 'new batter' / 'next bowler' questions, like a scorer would."""
    nb = bw = ""
    html = client.get(url(m, "/screen"), headers=HX).text
    for _ in range(4):
        if "Select the new batter" in html:
            nb = re.search(r"screen\?nb=(\d+)", html).group(1)
            html = client.get(url(m, f"/screen?nb={nb}&bw={bw}"), headers=HX).text
        elif "Select the next bowler" in html:
            bw = re.search(r'hx-get="[^"]*bw=(\d+)"', html).group(1)  # the first bowler who is allowed
            html = client.get(url(m, f"/screen?nb={nb}&bw={bw}"), headers=HX).text
        else:
            break
    return html


def score(client, m, act):
    html = prompt(client, m)
    return client.post(url(m, "/ball"), headers=HX,
                       data={"rid": rid_of(html), "act": act, "nb": hid(html, "nb"), "bw": hid(html, "bw")})


def wicket(client, m, wtype, **fields):
    html = prompt(client, m)
    return client.post(url(m, "/wicket"), headers=HX, data={
        "rid": rid_of(html), "wtype": wtype, "nb": hid(html, "nb"), "bw": hid(html, "bw"), **fields})


def post(client, m, tail, **fields):
    html = prompt(client, m)
    return client.post(url(m, tail), headers=HX, data={"rid": rid_of(html), **fields})


def balls(session):
    return session.scalars(select(Ball).order_by(Ball.innings_id, Ball.seq_no)).all()


def live(session, m):
    return scoring_service.load(session, m.id)


# ------------------------------------------------------------------ login and roles
def test_scoring_needs_login(client, session):
    m, *_ = live_match(session)
    assert client.get(url(m)).status_code == 303
    assert client.post(url(m, "/ball"), data={"rid": "x", "act": "run:1"}).status_code == 303
    assert client.get("/score").status_code == 303


def test_scorer_role_can_score_but_not_use_the_admin_pages(client, session, monkeypatch):
    monkeypatch.setattr(get_settings(), "scorer_pin", "4321")
    m, ta, tb, ids = live_match(session)
    assert client.post("/login", data={"pin": "wrong"}).status_code == 401
    r = client.post("/login", data={"pin": "4321"})
    assert r.status_code == 303 and r.headers["location"] == "/score"
    assert "Matches to score" in client.get("/score").text
    assert client.get(url(m)).status_code == 200
    assert score(client, m, "run:1").status_code == 200 and len(balls(session)) == 1
    assert balls(session)[0].created_by.startswith("Scorer")
    for path in ("/players", "/teams", "/seasons", "/import", "/rulesets", "/matches", "/matches/new"):
        r = client.get(path)
        assert r.status_code == 303 and r.headers["location"] == "/login", path
    assert "Only an admin" in client.post(url(m, "/reopen"), headers=HX).text


# ------------------------------------------------------------------ adding balls
def test_add_ball(client, session):
    login(client)
    m, ta, tb, ids = live_match(session)
    page = client.get(url(m))
    assert page.status_code == 200 and 'value="run:4"' in page.text and "A1 Player" in page.text
    assert "Select the new batter" not in page.text and "Select the next bowler" not in page.text
    r = score(client, m, "run:4")
    assert 'sc-score">4/0' in r.text and "0.1 / 6 ov" in r.text and 'class="chip b">4<' in r.text
    b = session.scalars(select(Ball)).one()
    assert (b.runs_off_bat, b.seq_no, b.over_no, b.ball_in_over, b.legal_ball_flag) == (4, 1, 0, 1, True)
    assert (b.striker_id, b.non_striker_id, b.bowler_id) == (ids[ta.id][0], ids[ta.id][1], ids[tb.id][0])
    assert b.created_by.startswith("Admin") and b.is_deleted is False and b.is_free_hit is False


def test_odd_runs_swap_strike_on_screen(client, session):
    login(client)
    m, *_ = live_match(session)
    r = score(client, m, "run:1")
    assert "A2 Player *" in r.text and "A1 Player *" not in r.text


def test_double_tap_does_not_score_twice(client, session):
    login(client)
    m, *_ = live_match(session)
    html = prompt(client, m)
    data = {"rid": rid_of(html), "act": "run:1"}
    first = client.post(url(m, "/ball"), data=data, headers=HX)
    second = client.post(url(m, "/ball"), data=data, headers=HX)  # same one-time id: a double tap
    assert len(balls(session)) == 1
    assert 'sc-score">1/0' in first.text and 'sc-score">1/0' in second.text and "already recorded" in second.text
    assert len(session.scalars(select(ScoringRequest)).all()) == 1
    third = client.post(url(m, "/ball"), data={"rid": rid_of(second.text), "act": "run:1"}, headers=HX)
    assert len(balls(session)) == 2 and 'sc-score">2/0' in third.text


def test_wide_no_ball_free_hit_and_byes(client, session):
    login(client)
    m, ta, tb, ids = live_match(session)
    r = score(client, m, "wide:1")                       # wide + 1 run
    assert "2wd" in r.text
    r = score(client, m, "noball:4:0")                   # no ball, 4 off the bat
    assert "FREE HIT" in r.text
    r = score(client, m, "run:6")                        # the free hit
    assert "FREE HIT" not in r.text
    score(client, m, "bye:2")
    r = score(client, m, "legbye:1")
    rows = balls(session)
    assert [(b.extra_type, b.extra_runs, b.runs_off_bat, b.legal_ball_flag, b.is_free_hit) for b in rows] == [
        ("wide", 2, 0, False, False), ("noball", 1, 4, False, False), ("none", 0, 6, True, True),
        ("bye", 2, 0, True, False), ("legbye", 1, 0, True, False)]
    assert 'sc-score">16/0' in r.text and "0.3 / 6 ov" in r.text
    assert "A1 Player *" in r.text  # strike changed after the wide+1 and again after the leg bye: back to A1


def test_unknown_button_and_bad_request_are_refused_politely(client, session):
    login(client)
    m, *_ = live_match(session)
    html = prompt(client, m)
    r = client.post(url(m, "/ball"), data={"rid": rid_of(html), "act": "run:99999x"}, headers=HX)
    assert r.status_code == 200 and "Invalid button" in r.text and balls(session) == []
    r = client.post(url(m, "/ball"), data={"act": "run:1"}, headers=HX)
    assert "Missing request id" in r.text and balls(session) == []


# ------------------------------------------------------------------ wickets
def test_wicket_flow_forces_a_new_batter(client, session):
    login(client)
    m, ta, tb, ids = live_match(session)
    r = wicket(client, m, "bowled")
    assert "Select the new batter" in r.text and "A3 Player" in r.text and "A1 Player" not in r.text.split("Select the new batter")[1]
    b = session.scalars(select(Ball)).one()
    assert (b.is_wicket, b.wicket_type, b.player_out_id, b.bowler_id) == (True, "bowled", ids[ta.id][0], ids[tb.id][0])
    # a ball without choosing the new batter is refused
    r = client.post(url(m, "/ball"), data={"rid": "f" * 32, "act": "run:1"}, headers=HX)
    assert "Choose the new batter" in r.text and len(balls(session)) == 1
    nb = ids[ta.id][2]
    screen = client.get(url(m, f"/screen?nb={nb}"), headers=HX).text
    assert f'name="nb" value="{nb}"' in screen and 'value="run:1"' in screen
    r = client.post(url(m, "/ball"), data={"rid": rid_of(screen), "act": "run:1", "nb": nb}, headers=HX)
    assert 'sc-score">1/1' in r.text and balls(session)[1].striker_id == nb


def test_caught_with_a_fielder_and_a_run_out_with_runs(client, session):
    login(client)
    m, ta, tb, ids = live_match(session)
    wicket(client, m, "caught", fielder=ids[tb.id][2])
    c = balls(session)[0]
    assert (c.wicket_type, c.fielder_id, c.player_out_id) == ("caught", ids[tb.id][2], ids[ta.id][0])
    r = wicket(client, m, "run_out", out=ids[ta.id][1], runs=1, ball="none", fielder=ids[tb.id][1])
    ro = balls(session)[1]
    assert (ro.wicket_type, ro.player_out_id, ro.runs_off_bat, ro.fielder_id, ro.bowler_id) == (
        "run_out", ids[ta.id][1], 1, ids[tb.id][1], ids[tb.id][0])
    assert 'sc-score">1/2' in r.text and "Select the new batter" in r.text


def test_wicket_rules_are_explained_not_crashed(client, session):
    login(client)
    m, ta, tb, ids = live_match(session)
    r = wicket(client, m, "bowled", ball="wide")                         # cannot be bowled off a wide
    assert "cannot be out" in r.text and balls(session) == []
    r = wicket(client, m, "run_out", ball="none")                        # nobody chosen
    assert "which batter" in r.text and balls(session) == []
    r = wicket(client, m, "run_out", out=ids[tb.id][0], ball="none")     # a fielder is not a batter
    assert "which batter" in r.text and balls(session) == []
    r = score(client, m, "noball:0:0")
    r = wicket(client, m, "bowled")                                      # free hit
    assert "free hit" in r.text and len(balls(session)) == 1


# ------------------------------------------------------------------ end of over
def test_end_of_over_forces_the_next_bowler_and_limits_are_applied(client, session):
    login(client)
    m, ta, tb, ids = live_match(session, overs=6, max_bowler=1)
    for _ in range(6):
        r = score(client, m, "run:0")
    assert "Select the next bowler" in r.text and "bowled the last over" in r.text and "disabled" in r.text
    bad = client.post(url(m, "/ball"), data={"rid": "e" * 32, "act": "run:0", "bw": ids[tb.id][0]}, headers=HX)
    assert "two in a row" in bad.text and len(balls(session)) == 6
    for _ in range(6):
        r = score(client, m, "run:0")                                   # over 2: the first allowed bowler is picked
    assert balls(session)[6].bowler_id == ids[tb.id][1] and "Select the next bowler" in r.text
    assert "already bowled 1 over(s)" in r.text and "bowled the last over" in r.text
    assert client.get(url(m, "/screen"), headers=HX).text.count("disabled") == 2


# ------------------------------------------------------------------ undo
def test_undo_last_ball_with_a_fresh_request_id(client, session):
    login(client)
    m, *_ = live_match(session)
    score(client, m, "run:1")
    score(client, m, "run:4")
    r = client.post(url(m, "/undo"), data={"rid": rid_of(prompt(client, m))}, headers=HX)
    rows = balls(session)
    assert [b.is_deleted for b in rows] == [False, True] and 'sc-score">1/0' in r.text and "Last ball undone" in r.text
    assert len(session.scalars(select(AuditLog).where(AuditLog.entity == "ball", AuditLog.action == "undo")).all()) == 1
    r = score(client, m, "run:2")
    assert balls(session)[-1].seq_no == 3 and 'sc-score">3/0' in r.text        # numbers keep counting past deleted balls
    client.post(url(m, "/undo"), data={"rid": rid_of(prompt(client, m))}, headers=HX)
    client.post(url(m, "/undo"), data={"rid": rid_of(prompt(client, m))}, headers=HX)
    r = client.post(url(m, "/undo"), data={"rid": rid_of(prompt(client, m))}, headers=HX)
    assert "no ball to undo" in r.text and all(b.is_deleted for b in balls(session))


def test_undo_a_wicket_brings_the_batter_back(client, session):
    login(client)
    m, ta, tb, ids = live_match(session)
    wicket(client, m, "bowled")
    r = client.post(url(m, "/undo"), data={"rid": "u" * 32}, headers=HX)
    assert "Select the new batter" not in r.text and 'sc-score">0/0' in r.text and "A1 Player *" in r.text


def test_double_tap_on_undo_undoes_one_ball(client, session):
    login(client)
    m, *_ = live_match(session)
    score(client, m, "run:1")
    score(client, m, "run:2")
    rid = rid_of(prompt(client, m))
    client.post(url(m, "/undo"), data={"rid": rid}, headers=HX)
    r = client.post(url(m, "/undo"), data={"rid": rid}, headers=HX)
    assert [b.is_deleted for b in balls(session)] == [False, True] and "already recorded" in r.text


# ------------------------------------------------------------------ mid-innings changes
def test_swap_batters(client, session):
    login(client)
    m, ta, tb, ids = live_match(session)
    score(client, m, "run:0")
    r = post(client, m, "/change/swap")
    last = balls(session)[-1]
    assert (last.extra_type, last.extra_runs, last.legal_ball_flag, last.striker_id) == ("penalty", 0, False, ids[ta.id][1])
    assert "A2 Player *" in r.text and 'sc-score">0/0' in r.text and "0.1 / 6 ov" in r.text


def test_replace_the_bowler_in_the_middle_of_an_over(client, session):
    login(client)
    m, ta, tb, ids = live_match(session)
    score(client, m, "run:1")
    r = post(client, m, "/change/bowler", bowler_id=ids[tb.id][1])
    assert balls(session)[-1].bowler_id == ids[tb.id][1] and "B2 Player" in r.text
    r = score(client, m, "run:0")                                     # no new bowler question mid-over
    assert balls(session)[-1].bowler_id == ids[tb.id][1] and "Select the next bowler" not in r.text
    r = post(client, m, "/change/bowler", bowler_id=ids[tb.id][1])
    assert "already bowling" in r.text
    state = live(session, m).state
    assert state.bowlers[ids[tb.id][0]].balls == 1 and state.bowlers[ids[tb.id][1]].balls == 1


def test_retire_a_batter(client, session):
    login(client)
    m, ta, tb, ids = live_match(session)
    r = post(client, m, "/change/retire", who=ids[ta.id][0], how="retired_hurt")
    b = balls(session)[-1]
    assert (b.wicket_type, b.is_wicket, b.legal_ball_flag, b.extra_type) == ("retired_hurt", True, False, "none")
    assert "Select the new batter" in r.text and 'sc-score">0/0' in r.text          # not a wicket
    nb = ids[ta.id][2]                                                               # A3 comes in
    screen = client.get(url(m, f"/screen?nb={nb}"), headers=HX).text
    client.post(url(m, "/ball"), data={"rid": rid_of(screen), "act": "run:1", "nb": nb}, headers=HX)
    st = live(session, m).state                                                      # one run: the batters crossed
    assert st.wickets == 0 and st.retired_hurt_ids == [ids[ta.id][0]]
    assert (st.striker_id, st.non_striker_id) == (ids[ta.id][1], nb)
    r = post(client, m, "/change/retire", who=ids[ta.id][1], how="retired_out")
    assert "Select the new batter" in r.text and 'sc-score">1/1' in r.text           # retired out is a wicket
    assert "retired hurt" in r.text                                                  # A1 may come back
    r = post(client, m, "/change/retire", who=ids[ta.id][1], how="other")
    assert "Choose retired hurt" in r.text


def test_add_a_substitute_who_can_then_bat(client, session):
    login(client)
    m, ta, tb, ids = live_match(session)
    outsider = services.create_player(session, {"first_name": "Zed", "last_name": "Outsider"})
    r = post(client, m, "/change/substitute", team_id=ta.id, player_id=outsider.id)
    row = session.scalars(select(MatchPlayer).where(MatchPlayer.player_id == outsider.id)).one()
    assert (row.team_id, row.is_playing, row.is_substitute) == (ta.id, True, True) and "Zed Outsider added" in r.text
    r = post(client, m, "/change/substitute", team_id=tb.id, first_name="Newbie", last_name="Kale")
    assert "Newbie Kale added" in r.text
    r = post(client, m, "/change/substitute", team_id=tb.id, first_name="Newbie", last_name="Kale")
    assert "same name" in r.text
    r = post(client, m, "/change/substitute", team_id=tb.id, first_name="Newbie", last_name="Kale", confirm_duplicate="1")
    assert "Newbie Kale added" in r.text
    r = post(client, m, "/change/substitute", team_id=tb.id, player_id=outsider.id)
    assert "other team" in r.text
    r = wicket(client, m, "bowled")
    assert "Zed Outsider" in r.text.split("Select the new batter")[1]         # the substitute can come in to bat


# ------------------------------------------------------------------ the one-scorer lock
def test_only_one_scorer_per_match_and_the_lock_expires(client, session, monkeypatch):
    monkeypatch.setattr(get_settings(), "scorer_pin", "4321")
    login(client)                                       # the admin is scoring
    m, *_ = live_match(session)
    assert "Someone else is scoring" not in client.get(url(m), headers=HX).text
    other = TestClient(app, follow_redirects=False)
    other.post("/login", data={"pin": "4321"})
    r = other.get(url(m), headers=HX)
    assert "Someone else is scoring" in r.text and "Take over" not in r.text
    r = other.post(url(m, "/ball"), data={"rid": "a" * 32, "act": "run:1"}, headers=HX)
    assert "Someone else is scoring" in r.text and balls(session) == []
    score(client, m, "run:1")
    assert len(balls(session)) == 1
    # the admin goes idle: after the time limit the other scorer can take over
    lock = session.scalars(select(ScorerLock)).one()
    lock.heartbeat_at = scorer_lock.utcnow() - timedelta(seconds=1000)
    session.commit()
    assert "Someone else is scoring" not in other.get(url(m), headers=HX).text
    assert session.scalars(select(ScorerLock)).one().owner_label.startswith("Scorer")
    r = client.get(url(m), headers=HX)                  # the admin is now locked out ...
    assert "Someone else is scoring" in r.text and "Take over" in r.text
    r = client.post(url(m, "/takeover"), headers=HX)    # ... but an admin can force the lock back
    assert "Someone else is scoring" not in r.text and session.scalars(select(ScorerLock)).one().owner_label.startswith("Admin")
    assert "Someone else is scoring" in other.get(url(m), headers=HX).text
    assert other.post(url(m, "/takeover"), headers=HX).text.count("Someone else is scoring") >= 1  # a scorer cannot force it


def test_lock_service_rules(session):
    m, *_ = live_match(session)
    now = scorer_lock.utcnow()
    assert scorer_lock.acquire(session, m.id, "A", "Scorer A", ttl=120, now=now).ok
    r = scorer_lock.acquire(session, m.id, "B", "Scorer B", ttl=120, now=now + timedelta(seconds=30))
    assert (r.ok, r.holder_label, r.idle_seconds) == (False, "Scorer A", 30)
    assert scorer_lock.acquire(session, m.id, "A", "Scorer A", ttl=120, now=now + timedelta(seconds=100)).ok  # refresh
    assert not scorer_lock.acquire(session, m.id, "B", "Scorer B", ttl=120, now=now + timedelta(seconds=160)).ok
    assert scorer_lock.acquire(session, m.id, "B", "Scorer B", ttl=120, now=now + timedelta(seconds=221)).ok  # idle > ttl
    assert not scorer_lock.acquire(session, m.id, "A", "Scorer A", ttl=120, now=now + timedelta(seconds=230)).ok
    assert scorer_lock.acquire(session, m.id, "A", "Scorer A", ttl=120, now=now + timedelta(seconds=231), force=True).ok
    scorer_lock.release(session, m.id, "B")
    assert len(session.scalars(select(ScorerLock)).all()) == 1
    scorer_lock.release(session, m.id, "A")
    assert session.scalars(select(ScorerLock)).all() == []


def test_request_ids_are_single_use(session):
    m, *_ = live_match(session)
    assert scoring_service.claim(session, m.id, "abc", "ball") is True
    assert scoring_service.claim(session, m.id, "abc", "ball") is False
    with pytest.raises(ScoringError):
        scoring_service.claim(session, m.id, "", "ball")


# ------------------------------------------------------------------ innings break, result, player of the match
def test_one_over_match_innings_break_result_and_player_of_the_match(client, session):
    login(client)
    m, ta, tb, ids = live_match(session, overs=1, max_bowler=1)
    for act in ("run:4", "run:1", "run:1", "run:0", "run:2", "run:1"):
        r = score(client, m, act)
    assert "Innings break" in r.text and "Target: <b>10</b>" in r.text
    assert session.get(Match, m.id).status == "innings_break"
    html = client.get(url(m, "/screen"), headers=HX).text
    bad = client.post(url(m, "/next-innings"), headers=HX, data={
        "rid": rid_of(html), "striker_id": ids[ta.id][0], "non_striker_id": ids[tb.id][1], "bowler_id": ids[ta.id][0]})
    assert "batting team" in bad.text and session.get(Match, m.id).status == "innings_break"
    r = client.post(url(m, "/next-innings"), headers=HX, data={
        "rid": rid_of(bad.text), "striker_id": ids[tb.id][0], "non_striker_id": ids[tb.id][1], "bowler_id": ids[ta.id][0]})
    assert session.get(Match, m.id).status == "live" and "Target 10" in r.text and "Need 10 from 6" in r.text
    inn2 = session.scalars(select(Innings).where(Innings.innings_no == 2)).one()
    assert (inn2.batting_team_id, inn2.bowling_team_id, inn2.status) == (tb.id, ta.id, "in_progress")
    score(client, m, "run:6")
    r = score(client, m, "run:4")                                     # 10: the chase is finished
    assert "Bravo won by 4 wickets" in r.text
    match = session.get(Match, m.id)
    assert (match.status, match.result_type, match.winner_id, match.margin_text) == (
        "completed", "win", tb.id, "Bravo won by 4 wickets")
    r = client.post(url(m, "/pom"), data={"rid": rid_of(r.text), "player_id": ids[tb.id][0]}, headers=HX)
    assert session.get(Match, m.id).player_of_match_id == ids[tb.id][0] and "Player of the match: <b>B1 Player</b>" in r.text
    r = client.post(url(m, "/pom"), data={"rid": rid_of(r.text), "player_id": ids[tb.id][5]}, headers=HX)  # B6 did not play
    assert "played in this match" in r.text
    r = client.post(url(m, "/ball"), data={"rid": "z" * 32, "act": "run:1"}, headers=HX)
    assert "not live" in r.text and len([b for b in balls(session) if not b.is_deleted]) == 8


def test_a_tie_goes_to_a_super_over_when_it_is_enabled(client, session):
    login(client)
    m, ta, tb, ids = live_match(session, overs=1, max_bowler=1, super_over=True)
    for _ in range(6):
        score(client, m, "run:1")                                     # Alpha 6
    html = client.get(url(m, "/screen"), headers=HX).text
    client.post(url(m, "/next-innings"), headers=HX, data={
        "rid": rid_of(html), "striker_id": ids[tb.id][0], "non_striker_id": ids[tb.id][1], "bowler_id": ids[ta.id][0]})
    for act in ("run:1",) * 5 + ("bye:1",):
        r = score(client, m, act)                                     # Bravo 6: tied
    assert "Scores are level" in r.text and session.get(Match, m.id).status == "innings_break"
    html = client.get(url(m, "/screen"), headers=HX).text
    r = client.post(url(m, "/next-innings"), headers=HX, data={           # super over 1: Bravo bat
        "rid": rid_of(html), "striker_id": ids[tb.id][2], "non_striker_id": ids[tb.id][3], "bowler_id": ids[ta.id][2]})
    assert "SUPER OVER" in r.text
    for act in ("run:6", "run:6", "run:0", "run:0", "run:0", "run:0"):
        r = score(client, m, act)                                     # 12
    assert "Super over target: <b>13</b>" in r.text
    html = client.get(url(m, "/screen"), headers=HX).text
    client.post(url(m, "/next-innings"), headers=HX, data={               # super over 2: Alpha bat
        "rid": rid_of(html), "striker_id": ids[ta.id][0], "non_striker_id": ids[ta.id][1], "bowler_id": ids[tb.id][4]})
    for act in ("run:6", "run:6", "run:6"):
        r = score(client, m, act)
    match = session.get(Match, m.id)
    assert (match.status, match.result_type, match.winner_id) == ("completed", "super_over", ta.id)
    assert "(super over)" in match.margin_text and "(super over)" in r.text
    assert sorted(i.innings_no for i in session.scalars(select(Innings)) if i.is_super_over) == [3, 4]


def test_undo_after_the_innings_ended_and_admin_reopen(client, session):
    login(client)
    m, ta, tb, ids = live_match(session, overs=1, max_bowler=1)
    for _ in range(6):
        score(client, m, "run:1")
    assert session.get(Match, m.id).status == "innings_break"
    r = client.post(url(m, "/undo"), data={"rid": rid_of(client.get(url(m, "/screen"), headers=HX).text)}, headers=HX)
    assert session.get(Match, m.id).status == "live" and 'sc-score">5/0' in r.text and "Last ball undone" in r.text
    assert session.scalars(select(Innings).where(Innings.innings_no == 1)).one().status == "in_progress"
    score(client, m, "run:1")                                          # innings 1 ends again with 6
    html = client.get(url(m, "/screen"), headers=HX).text
    client.post(url(m, "/next-innings"), headers=HX, data={
        "rid": rid_of(html), "striker_id": ids[tb.id][0], "non_striker_id": ids[tb.id][1], "bowler_id": ids[ta.id][0]})
    score(client, m, "run:6")
    r = score(client, m, "run:6")
    assert session.get(Match, m.id).status == "completed"
    r = client.post(url(m, "/undo"), data={"rid": "q" * 32}, headers=HX)
    assert "reopen" in r.text and session.get(Match, m.id).status == "completed"
    r = client.post(url(m, "/reopen"), headers=HX)
    match = session.get(Match, m.id)
    assert (match.status, match.winner_id, match.margin_text) == ("live", None, None) and "Match reopened" in r.text
    r = client.post(url(m, "/undo"), data={"rid": rid_of(prompt(client, m))}, headers=HX)
    assert 'sc-score">6/0' in r.text
    r = score(client, m, "run:6")
    assert session.get(Match, m.id).status == "completed"


# ------------------------------------------------------------------ ACCEPTANCE: a full 6-over match
def test_acceptance_score_a_full_six_over_match(client, session):
    login(client)
    m, ta, tb, ids = live_match(session, overs=6, max_bowler=2)
    page = client.get(url(m))                                          # land on the scoring screen with openers + bowler
    assert page.status_code == 200 and "A1 Player *" in page.text and "A2 Player" in page.text and "B1 Player" in page.text
    # over 1: a wide, a no-ball with a free hit six, runs
    for act in ("run:1", "wide:0", "noball:4:0", "run:6", "run:0", "run:2", "run:1", "run:0"):
        score(client, m, act)
    # over 2: a wicket on the first ball (the bowler and the new batter are chosen by the scorer)
    r = wicket(client, m, "bowled")
    assert "Select the new batter" in r.text
    score(client, m, "run:6")
    r = client.post(url(m, "/undo"), data={"rid": rid_of(prompt(client, m))}, headers=HX)   # a mistake: undo it
    assert "Last ball undone" in r.text
    score(client, m, "run:4")
    for _ in range(80):                                                # play the rest of the innings with dot balls
        r = score(client, m, "run:0")
        if "Innings break" in r.text:
            break
    ctx = live(session, m)
    first = ctx.states[0]
    assert (ctx.match.status, first.end_reason, first.overs, first.wickets) == ("innings_break", "overs", "6.0", 1)
    assert first.runs == 1 + 1 + 5 + 6 + 0 + 2 + 1 + 0 + 4 and first.extras.wides == 1 and first.extras.noballs == 1
    assert any(b.is_deleted for b in balls(session))
    assert f"Target: <b>{first.runs + 1}</b>" in r.text
    # second innings: Bravo chase
    html = client.get(url(m, "/screen"), headers=HX).text
    r = client.post(url(m, "/next-innings"), headers=HX, data={
        "rid": rid_of(html), "striker_id": ids[tb.id][0], "non_striker_id": ids[tb.id][1], "bowler_id": ids[ta.id][0]})
    assert f"Target {first.runs + 1}" in r.text
    for _ in range(40):
        r = score(client, m, "run:6")
        if "won by" in r.text:
            break
    match = session.get(Match, m.id)
    assert (match.status, match.result_type, match.winner_id, match.margin_text) == (
        "completed", "win", tb.id, "Bravo won by 4 wickets")
    assert "Bravo won by 4 wickets" in r.text
    r = client.post(url(m, "/pom"), data={"rid": rid_of(r.text), "player_id": ids[tb.id][0]}, headers=HX)
    assert session.get(Match, m.id).player_of_match_id == ids[tb.id][0]


# ------------------------------------------------------------------ the button parsers (no database)
def test_buttons_become_the_right_deliveries():
    r = Rules(overs_per_innings=6, players_per_team=5, wide_runs=1, noball_runs=1, free_hit_on_noball=True,
              wide_rebowl=True, last_man_batting_allowed=False)
    d = scoring_service.delivery_from_act("wide:2", r)
    assert (d.extra_type, d.extra_runs, d.runs_off_bat) == ("wide", 3, 0)
    d = scoring_service.delivery_from_act("noball:4:0", r)
    assert (d.extra_type, d.extra_runs, d.runs_off_bat) == ("noball", 1, 4)
    d = scoring_service.delivery_from_act("noball:0:2", r)
    assert (d.extra_runs, d.runs_off_bat) == (3, 0)
    assert scoring_service.delivery_from_act("run:6", r).runs_off_bat == 6
    for bad in ("", "run", "run:x", "wide:1:2", "zzz:1", "run:-1"):
        with pytest.raises(ScoringError):
            scoring_service.delivery_from_act(bad, r)
    d = scoring_service.wicket_delivery(r, "run_out", 2, 13, 1, "noball")
    assert (d.wicket_type, d.player_out_id, d.fielder_id, d.runs_off_bat, d.extra_type, d.extra_runs) == (
        "run_out", 2, 13, 1, "noball", 1)
    d = scoring_service.wicket_delivery(r, "stumped", 99, 13, 3, "wide")
    assert (d.player_out_id, d.extra_runs, d.runs_off_bat) == (None, 1, 0)
    for wtype, ball in (("bowled", "wide"), ("caught", "noball"), ("nonsense", "none")):
        with pytest.raises(ScoringError):
            scoring_service.wicket_delivery(r, wtype, None, None, 0, ball)