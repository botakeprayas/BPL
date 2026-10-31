"""Login-protected admin pages."""
from app import services
from app.config import get_settings


def login(client):
    assert client.post("/login", data={"pin": get_settings().admin_pin}).status_code == 303


def test_routes_require_login(client):
    for path in ("/players", "/teams", "/seasons", "/players/new"):
        r = client.get(path)
        assert r.status_code == 303 and r.headers["location"] == "/login"
    assert client.post("/teams/new", data={"name": "X"}).status_code == 303
    assert client.post("/login", data={"pin": "definitely-wrong"}).status_code == 401


def test_full_flow_through_web(client, session):
    login(client)
    r = client.post("/teams/new", data={"name": "Thunder XI", "short_name": "THU", "color": "#0b5d3b"})
    assert r.status_code == 303
    r = client.post("/teams/new", data={"name": "thunder xi"})
    assert r.status_code == 400 and "already exists" in r.text

    r = client.post("/players/new", data={"first_name": "Rahul", "last_name": "Patil", "age": "24",
                                          "role": "bowler", "bowling_style": "right_arm_pace"})
    assert r.status_code == 303
    r = client.post("/players/new", data={"first_name": "Rahul", "last_name": "Patil"})
    assert r.status_code == 409 and "Possible duplicate" in r.text
    r = client.post("/players/new", data={"first_name": "Bad", "role": "Bowler"})  # not an allowed value
    assert r.status_code == 400

    page = client.get("/players")
    assert page.status_code == 200 and "Rahul Patil" in page.text and "Bowler" in page.text
    assert 'value="Rahul"' in client.get("/players?q=Rahul").text  # search box keeps what you typed
    assert client.get("/teams").status_code == 200 and client.get("/seasons").status_code == 200

    # season + assign + transfer through the forms
    services.create_team(session, "Strikers CC")
    client.post("/seasons", data={"name": "BPL Season 5", "year": "2026"})
    season = services.list_seasons(session)[0]
    p = services.list_players(session)[0]
    t1, t2 = services.list_teams(session)
    r = client.post(f"/seasons/{season.id}/assign", data={"player_id": p.id, "team_id": t1.id})
    assert r.status_code == 303
    r = client.post(f"/seasons/{season.id}/transfer", data={"player_id": p.id, "to_team_id": t2.id})
    assert r.status_code == 303
    assert len(services.player_history(session, p.id)) == 2
    assert client.get(f"/seasons/{season.id}").status_code == 200
    assert client.get(f"/players/{p.id}").status_code == 200


def test_navbar_changes_with_login(client):
    assert "Admin login" in client.get("/").text
    login(client)
    html = client.get("/").text
    assert "Logout" in html and 'href="/players"' in html


def test_upload_rejects_fake_image_and_accepts_real_png(client, tmp_path, monkeypatch):
    monkeypatch.setattr("app.uploads.UPLOAD_DIR", tmp_path)  # keep test files out of app/static
    login(client)
    r = client.post("/teams/new", data={"name": "Fake"}, files={"logo": ("x.png", b"<html>not an image", "image/png")})
    assert r.status_code == 400 and "not a valid" in r.text
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    r = client.post("/teams/new", data={"name": "Real"}, files={"logo": ("logo.png", png, "image/png")})
    assert r.status_code == 303
    assert len(list(tmp_path.glob("*.png"))) == 1