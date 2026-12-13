"""Business logic (pure Python, no FastAPI). Routers call these through `from app import services`."""
from app.services.errors import DuplicateWarning, ValidationError
from app.services.membership_service import (
    active_membership,
    assign_player,
    player_history,
    season_roster,
    set_roles,
    transfer_player,
)
from app.services.player_service import (
    BATTING_LABELS,
    BOWLING_LABELS,
    ROLE_LABELS,
    create_player,
    current_teams,
    find_duplicate_players,
    list_players,
    set_player_active,
    update_player,
)
from app.services.season_service import (
    SEASON_STATUSES,
    create_season,
    list_seasons,
    set_season_status,
    set_tie_breakers,
)
from app.services.team_service import DEFAULT_COLOR, create_team, list_teams, set_team_active, update_team
from app.services import statistics
from app.services import corrections
from app.services import scorer_assignment

__all__ = [
    "BATTING_LABELS", "BOWLING_LABELS", "DEFAULT_COLOR", "ROLE_LABELS", "SEASON_STATUSES",
    "DuplicateWarning", "ValidationError",
    "active_membership", "assign_player", "create_player", "create_season", "create_team",
    "current_teams", "find_duplicate_players", "list_players", "list_seasons", "list_teams",
    "player_history", "season_roster", "set_player_active", "set_roles", "set_season_status",
    "set_team_active", "set_tie_breakers", "transfer_player", "update_player", "update_team",
    "statistics", "corrections", "scorer_assignment",
]