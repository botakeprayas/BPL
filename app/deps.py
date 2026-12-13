import hmac
import secrets
import uuid
from datetime import date

from fastapi import Request
from fastapi.responses import RedirectResponse

from app.services import ValidationError


class NotAuthenticated(Exception):
    pass


def require_admin(request: Request):
    """Router dependency: not logged in -> NotAuthenticated -> redirect to /login (see main.py)."""
    if not request.session.get("admin"):
        raise NotAuthenticated()

def require_scorer(request: Request):
    """Scoring pages: the admin or a logged-in scorer. (Admin pages still need require_admin.)"""
    if not (request.session.get("admin") or request.session.get("role") == "scorer"):
        raise NotAuthenticated()


def scorer_identity(request: Request) -> tuple[str, str]:
    """(owner_id, label) used for the one-scorer-per-match lock and the audit trail."""
    sid = request.session.get("scorer_id")
    if not sid:
        sid = request.session["scorer_id"] = uuid.uuid4().hex
    who = "Admin" if request.session.get("admin") else "Scorer"
    return sid, f"{who} {sid[:4]}"

def pin_ok(given: str, expected: str) -> bool:
    return hmac.compare_digest((given or "").encode(), expected.encode())


def password_ok(given: str, encoded_hash: str) -> bool:
    """Verify an Argon2 password hash. Empty hashes fall back to PIN login."""
    if not given or not encoded_hash:
        return False
    try:
        from argon2 import PasswordHasher
        PasswordHasher().verify(encoded_hash, given)
        return True
    except Exception:
        return False


def require_viewer(request: Request):
    if not (request.session.get("admin") or request.session.get("role") in ("scorer", "viewer")):
        raise NotAuthenticated()


def csrf_token(request: Request) -> str:
    token = request.session.get("_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["_csrf"] = token
    return token


def flash(request: Request, msg: str, kind: str = "ok"):
    request.session["flash"] = {"msg": msg, "kind": kind}


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def parse_date(s: str | None):
    s = (s or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise ValidationError("Dates must be in YYYY-MM-DD format.")


def int_or_none(s: str | None, label: str = "Number"):
    s = (s or "").strip()
    if not s:
        return None
    try:
        return int(s)
    except ValueError:
        raise ValidationError(f"{label} must be a whole number.")