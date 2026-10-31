from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.config import BASE_DIR, get_settings
from app.deps import NotAuthenticated
from app.routers import auth, health, pages, players, seasons, teams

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