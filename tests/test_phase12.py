from pathlib import Path

from argon2 import PasswordHasher
from sqlalchemy import select

from app.deps import password_ok
from app.models import ScorerAssignment
from app.services import scorer_assignment
from app.services.export_service import export_csv, export_xlsx
from tests.test_models import make_match_context


def test_argon2_password_verification():
    hasher = PasswordHasher()
    encoded = hasher.hash("strong-password")
    assert password_ok("strong-password", encoded)
    assert not password_ok("wrong-password", encoded)
    assert not password_ok("anything", "")


def test_per_match_scorer_assignment_is_enforced(session):
    _, _, match, *_ = make_match_context(session)
    session.commit()
    assert scorer_assignment.is_allowed(session, match.id, "scorer-1", False)

    row = scorer_assignment.assign(
        session,
        match.id,
        "scorer-1",
        "Ground one",
        "Admin",
    )
    assert row.scorer_id == "scorer-1"
    assert scorer_assignment.is_allowed(session, match.id, "scorer-1", False)
    assert not scorer_assignment.is_allowed(session, match.id, "scorer-2", False)
    assert scorer_assignment.is_allowed(session, match.id, "scorer-2", True)

    scorer_assignment.remove(session, match.id, "scorer-1")
    assert session.scalar(
        select(ScorerAssignment).where(ScorerAssignment.match_id == match.id)
    ) is None


def test_csv_and_excel_exports_have_headers(session):
    _, _, match, *_ = make_match_context(session)
    session.commit()

    csv_data = export_csv(session, "matches").decode("utf-8-sig")
    assert "id,season_id,team_a_id" in csv_data

    xlsx_data = export_xlsx(session, "players")
    assert xlsx_data.startswith(b"PK")


def test_admin_operations_routes_and_download(client, session):
    from tests.test_scoring_api import login

    login(client)
    page = client.get("/admin/operations")
    assert page.status_code == 200
    assert "Download backup" in page.text
    assert "Restore" in page.text

    export = client.get("/admin/exports/players?format=csv")
    assert export.status_code == 200
    assert "text/csv" in export.headers["content-type"]

    backup = client.get("/admin/backup/download")
    assert backup.status_code == 200
    assert len(backup.content) > 0


def test_health_version_and_production_files():
    assert Path("Dockerfile").exists()
    assert Path("docker-compose.yml").exists()
    assert Path("scripts/backup_db.py").exists()
    assert Path("scripts/restore_db.py").exists()
    assert Path("app/static/service-worker.js").exists()
    assert Path("app/static/js/offline_scoring.js").exists()


def test_health_and_version_routes(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/health/db").json()["database"] == "connected"
    assert client.get("/version").json()["phase"] == "12"
