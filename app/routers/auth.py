from fastapi import APIRouter, Form, Request

from app.config import get_settings
from app.deps import pin_ok, redirect
from app.templating import templates

router = APIRouter()


@router.get("/login")
def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {"error": None, "page_title": "Login"})


@router.post("/login")
def login(request: Request, pin: str = Form("")):
    settings = get_settings()
    if pin_ok(pin, settings.admin_pin):
        request.session.clear()
        request.session["admin"] = True
        return redirect("/players")
    if settings.scorer_pin and pin_ok(pin, settings.scorer_pin):
        request.session.clear()
        request.session["role"] = "scorer"  # can score matches, cannot use the admin pages
        return redirect("/score")
    return templates.TemplateResponse(
        request, "login.html", {"error": "Wrong PIN.", "page_title": "Login"}, status_code=401
    )


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return redirect("/login")