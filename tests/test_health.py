from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_ok():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_home_page_renders_navbar():
    response = client.get("/")
    assert response.status_code == 200
    assert "BPL Cricket" in response.text
    assert 'id="nav-toggle"' in response.text
    assert 'name="viewport"' in response.text
