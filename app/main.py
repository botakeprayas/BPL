import logging
import time

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.config import BASE_DIR, get_settings
from app.deps import NotAuthenticated
from app.routers import (
    auth,
    health,
    history,
    imports,
    match_start,
    matches,
    operations,
    pages,
    players,
    public,
    rulesets,
    scoring,
    seasons,
    statistics,
    teams,
)
from app.security import csrf_middleware
from app.templating import templates

settings = get_settings()
logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")

# Tables are created ONLY by Alembic migrations (never by create_all at startup).
app = FastAPI(title=settings.app_name, debug=settings.debug)
app.middleware("http")(csrf_middleware)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    same_site="lax",
    max_age=60 * 60 * 12,
    https_only=settings.environment.lower() != "dev",
)


@app.middleware("http")
async def production_headers(request: Request, call_next):
    started = time.monotonic()
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    if settings.environment.lower() != "dev":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    logger = logging.getLogger("bpl.requests")
    logger.info(
        "%s %s -> %s %.3fs",
        request.method,
        request.url.path,
        response.status_code,
        time.monotonic() - started,
    )
    return response
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.exception_handler(NotAuthenticated)
async def _not_authenticated(request, exc):
    return RedirectResponse("/login", status_code=303)


app.include_router(health.router)
app.include_router(pages.router)
app.include_router(auth.router)
app.include_router(teams.router)
app.include_router(players.router)
app.include_router(seasons.router)
app.include_router(imports.router)
app.include_router(operations.router)
app.include_router(history.router)
app.include_router(rulesets.router)
app.include_router(matches.router)
app.include_router(scoring.router)  # before match_start: its /score page replaces the Phase 5 placeholder
app.include_router(scoring.home_router)
app.include_router(match_start.router)
app.include_router(public.router)  # no login: live list, Match Center, QR
app.include_router(public.ws_router)  # live-update WebSocket
app.include_router(statistics.router)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        return templates.TemplateResponse(
            request,
            "error.html",
            {"status": 404, "title": "Page not found", "message": "The page could not be found.",
             "page_title": "Not found"},
            status_code=404,
        )
    return await http_exception_handler(request, exc)


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    logging.getLogger("bpl.errors").exception("Unhandled error on %s", request.url.path)
    return templates.TemplateResponse(
        request,
        "error.html",
        {"status": 500, "title": "Something went wrong",
         "message": "The request could not be completed. Please try again.",
         "page_title": "Server error"},
        status_code=500,
    )