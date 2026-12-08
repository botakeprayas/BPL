"""Public (no login) pages, the live-update WebSocket, share links and rate limiting."""
import queue
import threading
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import services
from app.config import get_settings
from app.db import get_db
from app.main import app
from app.ratelimit import public_limiter, ws_cap
from app.realtime import manager
from app.services import match_service, matchcenter
from app.services import ruleset_service as rules
from tests.test_scoring_api import HX, live_match, login, prompt, rid_of, score, wicket
from tests.test_scoring_api import url as score_url


@pytest.fixture(autouse=True)
def fresh_limits():
    public_limiter.reset()
    ws_cap.reset()
    yield
    public_limiter.reset()
    ws_cap.reset()


@pytest.fixture()
def viewer(session):
    """A spectator: no login, its own cookies."""
    app.dependency_overrides[get_db] = lambda: session
    yield TestClient(app, follow_redirects=False)
    app.dependency_overrides.clear()


@pytest.fixture()
def ws_client(session):
    """One shared event loop for HTTP and WebSocket calls (needed to test live pushes)."""
    app.dependency_overrides[get_db] = lambda: session
    with TestClient(app, follow_redirects=False) as c:
        yield c
    app.dependency_overrides.clear()


def recv(ws, timeout=3.0):
    """ws.receive_json() with a time limit, so a broken push fails the test instead of hanging it."""
    box: queue.Queue = queue.Queue()
    threading.Thread(target=lambda: box.put(ws.receive_json()), daemon=True).start()
    try:
        return box.get(timeout=timeout)
    except queue.Empty:
        raise AssertionError("no WebSocket message arrived in time")


# ------------------------------------------------------------------ no login needed
def test_public_pages_need_no_login(viewer, session):
    m, ta, tb, ids = live_match(session)
    r = viewer.get("/live")
    assert r.status_code == 200 and "Alpha v Bravo" in r.text and "Live now" in r.text
    assert viewer.get("/live/list").status_code == 200
    page = viewer.get(f"/m/{m.id}")
    assert page.status_code == 200 and "Alpha v Bravo" in page.text and 'id="mc"' in page.text
    assert "hx-post" not in page.text and "Take over" not in page.text and "Undo" not in page.text  # no scorer controls
    for tab in ("live", "scorecard", "commentary", "summary"):
        assert viewer.get(f"/m/{m.id}/tab/{tab}").status_code == 200, tab
    assert viewer.get(f"/m/{m.id}/version").json()["v"].startswith("live.")


def test_the_tabs_show_the_match(client, viewer, session):
    login(client)
    m, ta, tb, ids = live_match(session)
    score(client, m, "run:1")
    score(client, m, "run:4")
    score(client, m, "wide:1")
    wicket(client, m, "caught", fielder=ids[tb.id][2])
    live = viewer.get(f"/m/{m.id}/tab/live").text
    assert "7/1" in live and "B1 Player" in live and "Latest" in live and 'class="chip w"' in live
    card = viewer.get(f"/m/{m.id}/tab/scorecard").text
    assert "Alpha - innings 1" in card and "c B3 Player b B1 Player" in card and "Fall of wickets" in card
    assert "1-7" in card and "Extras 2" in card and "Bravo bowling" in card
    comm = viewer.get(f"/m/{m.id}/tab/commentary").text
    assert "B1 Player to A1 Player, 1 run" in comm and "WIDE, 2 runs" in comm
    assert "OUT! A1 Player c B3 Player b B1 Player (1-7)" in comm and 'data-inn="1"' in comm
    assert "B1 Player" in viewer.get(f"/m/{m.id}/tab/commentary?inn=1").text
    assert "B1 Player" in viewer.get(f"/m/{m.id}/tab/commentary?inn=9").text       # unknown innings: the latest
    summary = viewer.get(f"/m/{m.id}/tab/summary").text
    assert 'id="chart-worm"' in summary and 'id="chart-data"' in summary and "Alpha" in summary
    full = viewer.get(f"/m/{m.id}?tab=scorecard")
    assert 'data-tab="scorecard"' in full.text and "Fall of wickets" in full.text
    assert 'data-tab="live"' in viewer.get(f"/m/{m.id}?tab=nonsense").text


def test_a_match_that_has_not_started_and_unknown_ids(viewer, session):
    season = services.create_season(session, "BPL 2027", 2027)
    ta, tb = services.create_team(session, "Alpha"), services.create_team(session, "Bravo")
    rs = rules.create_ruleset(session, rules.PRESETS["box_6_5"]["values"])
    m = match_service.create_match(session, {"season_id": season.id, "team_a_id": ta.id, "team_b_id": tb.id,
                                             "ruleset_id": rs.id, "venue": "Ground 1", "scheduled_at": "2027-01-10T18:00"})
    assert "has not started yet" in viewer.get(f"/m/{m.id}/tab/live").text
    assert "appears when the match starts" in viewer.get(f"/m/{m.id}/tab/scorecard").text
    assert "starts with the first ball" in viewer.get(f"/m/{m.id}/tab/commentary").text
    assert viewer.get(f"/m/{m.id}/tab/summary").status_code == 200
    page = viewer.get("/live").text
    assert "Coming up" in page and "Alpha v Bravo" in page and "Ground 1" in page
    for path in ("/m/9999", "/m/9999/tab/live", "/m/9999/version", "/m/9999/qr.svg", f"/m/{m.id}/tab/nonsense"):
        assert viewer.get(path).status_code == 404, path


def test_live_list_sections(client, viewer, session):
    login(client)
    m, ta, tb, ids = live_match(session)
    score(client, m, "run:4")
    base = {"season_id": m.season_id, "team_a_id": ta.id, "team_b_id": tb.id, "ruleset_id": m.ruleset_id}
    later = match_service.create_match(session, {**base, "scheduled_at": "2027-02-01T10:00"})
    done = match_service.create_match(session, {**base, "scheduled_at": "2027-01-05T10:00"})
    done.status, done.margin_text = "completed", "Alpha won by 5 runs"
    session.commit()
    html = viewer.get("/live/list").text
    assert f"/m/{m.id}" in html and "<b>Alpha</b> 4/0" in html
    assert f"/m/{later.id}" in html and "Coming up" in html
    assert f"/m/{done.id}" in html and "Alpha won by 5 runs" in html


# ------------------------------------------------------------------ polling fallback support
def test_version_changes_with_every_scored_ball_and_undo(client, viewer, session):
    login(client)
    m, *_ = live_match(session)
    vurl = f"/m/{m.id}/version"
    v0 = viewer.get(vurl).json()["v"]
    score(client, m, "run:1")
    v1 = viewer.get(vurl).json()["v"]
    assert v1 != v0
    assert viewer.get(f"/m/{m.id}/tab/live").headers["X-Match-Version"] == v1
    client.post(score_url(m, "/undo"), data={"rid": rid_of(prompt(client, m))}, headers=HX)
    v2 = viewer.get(vurl).json()["v"]
    assert v2 not in (v0, v1)


# ------------------------------------------------------------------ rate limiting
def test_rate_limit_answers_429_with_retry_after(client, viewer, session, monkeypatch):
    monkeypatch.setattr(get_settings(), "public_rate_limit_per_minute", 3)
    for _ in range(3):
        assert viewer.get("/live").status_code == 200
    r = viewer.get("/live")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    assert viewer.get("/live/list").status_code == 429
    public_limiter.reset()
    assert viewer.get("/live").status_code == 200
    login(client)                                        # scorer and admin pages are not rate limited
    for _ in range(5):
        assert client.get("/score").status_code == 200


# ------------------------------------------------------------------ share link and QR code
def test_share_link_uses_the_public_base_url(viewer, session, monkeypatch):
    m, *_ = live_match(session)
    assert f'value="http://testserver/m/{m.id}"' in viewer.get(f"/m/{m.id}").text
    monkeypatch.setattr(get_settings(), "public_base_url", "http://192.168.1.20:8000/")
    assert f'value="http://192.168.1.20:8000/m/{m.id}"' in viewer.get(f"/m/{m.id}").text
    monkeypatch.setattr(matchcenter, "qr_available", lambda: False)
    assert "qr.svg" not in viewer.get(f"/m/{m.id}").text


def test_qr_code_is_an_svg(viewer, session):
    pytest.importorskip("segno")
    m, *_ = live_match(session)
    assert "/qr.svg" in viewer.get(f"/m/{m.id}").text
    r = viewer.get(f"/m/{m.id}/qr.svg")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml") and b"<svg" in r.content


# ------------------------------------------------------------------ ACCEPTANCE: live push
def test_websocket_receives_an_update_after_a_ball_is_added(ws_client, session):
    login(ws_client)
    m, ta, tb, ids = live_match(session)
    with ws_client.websocket_connect(f"/ws/m/{m.id}") as ws:
        hello = recv(ws)
        assert hello["type"] == "hello" and hello["match_id"] == m.id
        t0 = time.monotonic()
        score(ws_client, m, "run:4")                       # the scorer taps a four
        msg = recv(ws)
        assert msg["type"] == "update" and msg["match_id"] == m.id and msg["seq"] == hello["seq"] + 1
        assert time.monotonic() - t0 < 2.0                 # well inside the 2 second target
        ws_client.post(score_url(m, "/undo"), data={"rid": rid_of(prompt(ws_client, m))}, headers=HX)
        assert recv(ws)["seq"] == msg["seq"] + 1           # an undo is pushed too
        assert manager.count(m.id) == 1


def test_a_page_that_reconnects_gets_a_fresh_hello_and_rooms_clean_up(ws_client, session):
    m, *_ = live_match(session)
    for _ in range(2):
        with ws_client.websocket_connect(f"/ws/m/{m.id}") as ws:
            assert recv(ws)["type"] == "hello"
    deadline = time.monotonic() + 2
    while manager.count(m.id) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert manager.count(m.id) == 0


def test_too_many_connections_from_one_ip_are_turned_away(ws_client, session, monkeypatch):
    monkeypatch.setattr(get_settings(), "ws_max_per_ip", 1)
    m, *_ = live_match(session)
    with ws_client.websocket_connect(f"/ws/m/{m.id}") as first:
        assert recv(first)["type"] == "hello"
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with ws_client.websocket_connect(f"/ws/m/{m.id}") as second:
                second.receive_json()
        assert excinfo.value.code == 1013