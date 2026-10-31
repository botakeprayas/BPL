from fastapi.templating import Jinja2Templates

from app.config import BASE_DIR
from app.services import player_service

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

# One-time "flash" message stored in the session cookie; shown once by base.html.
templates.env.globals["get_flash"] = lambda request: request.session.pop("flash", None)

# Turn stored values (e.g. "right_hand") into display text; unknown/empty -> "-".
templates.env.filters["role_label"] = lambda v: player_service.ROLE_LABELS.get(v, v or "-")
templates.env.filters["batting_label"] = lambda v: player_service.BATTING_LABELS.get(v, v or "-")
templates.env.filters["bowling_label"] = lambda v: player_service.BOWLING_LABELS.get(v, v or "-")