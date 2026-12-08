from fastapi.templating import Jinja2Templates

from app.config import BASE_DIR
from app.services import match_service, player_service

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

# One-time "flash" message stored in the session cookie; shown once by base.html.
templates.env.globals["get_flash"] = lambda request: request.session.pop("flash", None)

# Turn stored values (e.g. "right_hand") into display text; unknown/empty -> "-".
templates.env.filters["role_label"] = lambda v: player_service.ROLE_LABELS.get(v, v or "-")
templates.env.filters["batting_label"] = lambda v: player_service.BATTING_LABELS.get(v, v or "-")
templates.env.filters["bowling_label"] = lambda v: player_service.BOWLING_LABELS.get(v, v or "-")

# Legal balls -> cricket overs notation (24 -> "4.0", 22 -> "3.4").
templates.env.filters["overs"] = lambda b: "-" if b is None else f"{b // 6}.{b % 6}"

# Match date/time helpers and status badge (label, css class).
templates.env.filters["dt"] = lambda d: "TBA" if d is None else d.strftime("%a %d %b %Y, %I:%M %p")
templates.env.filters["dt_input"] = lambda d: "" if d is None else d.strftime("%Y-%m-%dT%H:%M")
templates.env.filters["match_badge"] = match_service.status_badge