from fastapi import APIRouter, Form, Request

from app.config import get_settings
from app.deps import password_ok, pin_ok, redirect
from app.templating import templates

router = APIRouter()


@router.get("/login")
def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {"error": None, "page_title": "Login"})


@router.post("/login")
def login(request: Request, pin: str = Form("")):
    settings = get_settings()
    if password_ok(pin, settings.admin_password_hash) or pin_ok(pin, settings.admin_pin):
        request.session.clear()
        request.session["admin"] = True
        return redirect("/players")
    if settings.scorer_password_hash and password_ok(pin, settings.scorer_password_hash):
        request.session.clear()
        request.session["role"] = "scorer"
        return redirect("/score")
    if settings.scorer_pin and pin_ok(pin, settings.scorer_pin):
        request.session.clear()
        request.session["role"] = "scorer"
        return redirect("/score")
    if settings.viewer_password_hash and password_ok(pin, settings.viewer_password_hash):
        request.session.clear()
        request.session["role"] = "viewer"
        return redirect("/live")
    if settings.viewer_pin and pin_ok(pin, settings.viewer_pin):
        request.session.clear()
        request.session["role"] = "viewer"
        return redirect("/live")
    return templates.TemplateResponse(
        request, "login.html", {"error": "Wrong PIN.", "page_title": "Login"}, status_code=401
    )


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return redirect("/login")