import hmac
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


def pin_ok(given: str, expected: str) -> bool:
    return hmac.compare_digest((given or "").encode(), expected.encode())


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