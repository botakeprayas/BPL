from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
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
    pages,
    players,
    public,
    rulesets,
    scoring,
    seasons,
    statistics,
    teams,
)

settings = get_settings()

# Tables are created ONLY by Alembic migrations (never by create_all at startup).
app = FastAPI(title=settings.app_name, debug=settings.debug)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    same_site="lax",
    max_age=60 * 60 * 12,
    https_only=settings.environment.lower() != "dev",
)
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
app.include_router(history.router)
app.include_router(rulesets.router)
app.include_router(matches.router)
app.include_router(scoring.router)  # before match_start: its /score page replaces the Phase 5 placeholder
app.include_router(scoring.home_router)
app.include_router(match_start.router)
app.include_router(public.router)  # no login: live list, Match Center, QR
app.include_router(public.ws_router)  # live-update WebSocket
app.include_router(statistics.router)