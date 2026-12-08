"""Look-ups against the database used while planning an import (read-only), plus the few helpers
that write shared things (seasons, external ids) while applying one."""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import func, select

from app.models import ExternalRef, Player, Season, Team
from app.services import audit
from app.services.importing.base import ImportContext, RowError, norm, season_year


class Resolver:
    """Loads teams, players, seasons and external ids once per import run."""

    def __init__(self, db):
        self.db = db
        self.teams = {t.id: t for t in db.scalars(select(Team))}
        self.team_by_name = {norm(t.name).lower(): t for t in self.teams.values()}
        self.players = {p.id: p for p in db.scalars(select(Player))}
        self.players_by_name: dict[str, list[Player]] = defaultdict(list)
        for p in self.players.values():
            self.players_by_name[norm(p.full_name).lower()].append(p)
        self.season_by_name = {norm(s.name).lower(): s for s in db.scalars(select(Season))}
        self.team_ext: dict[str, int] = {}
        self.player_ext: dict[str, int] = {}
        self.ext_of_team: dict[int, str] = {}
        self.ext_of_player: dict[int, str] = {}
        for r in db.scalars(select(ExternalRef)):
            if r.entity == "team":
                self.team_ext[r.external_id] = r.object_id
                self.ext_of_team[r.object_id] = r.external_id
            else:
                self.player_ext[r.external_id] = r.object_id
                self.ext_of_player[r.object_id] = r.external_id

    # ---- teams
    def team_by_ext(self, ext: str):
        tid = self.team_ext.get(ext)
        return self.teams.get(tid) if tid else None

    def find_team(self, ext: str, name: str):
        """Team from an old id and/or a name. None if unknown."""
        if ext:
            t = self.team_by_ext(ext)
            if t:
                return t
        if name:
            return self.team_by_name.get(norm(name).lower())
        return None

    def find_team_any(self, value: str):
        """For cells that may hold either a team name or an old team id."""
        v = norm(value)
        return self.team_by_name.get(v.lower()) or self.team_by_ext(v)

    # ---- players
    def player_by_ext(self, ext: str):
        pid = self.player_ext.get(ext)
        return self.players.get(pid) if pid else None

    def players_named(self, name: str) -> list[Player]:
        return list(self.players_by_name.get(norm(name).lower(), []))

    def find_player(self, ext: str, name: str):
        """Existing player from an old id and/or a name; None if unknown.
        Raises RowError if the name is ambiguous."""
        if ext:
            p = self.player_by_ext(ext)
            if p:
                return p
        if name:
            named = self.players_named(name)
            if ext:  # id given but not linked yet: only accept a same-name player without another id
                named = [p for p in named if self.ext_of_player.get(p.id) in (None, ext)]
            if len(named) == 1:
                return named[0]
            if len(named) > 1:
                raise RowError(f"More than one player is named '{norm(name)}'; add a player_id to tell them apart.")
        return None


def season_ref(row: dict, ctx: ImportContext, res: Resolver):
    """Returns (season_name, existing Season or None, year). Adds a note when it will be created."""
    name = norm(row.get("season")) or norm(ctx.default_season)
    if not name:
        raise RowError("season is missing (add a 'season' column or fill 'Default season' on the import page).")
    season = res.season_by_name.get(name.lower())
    year = season.year if season else season_year(name)
    if year is None:
        raise RowError(
            f"Cannot tell the year of season '{name}'. Include the year in the name (e.g. 'BPL 2026') "
            "or create the season first."
        )
    if season is None:
        ctx.note(f"Season '{name}' does not exist yet and will be created (year {year}, status 'completed').")
    return name, season, year


# ------------------------------------------------------------ writing helpers (apply step)
def audit_user(ctx: ImportContext) -> str:
    return f"import:{ctx.user}"[:100]


def ensure_season(db, name: str, ctx: ImportContext) -> Season:
    key = norm(name).lower()
    if key in ctx.season_cache:
        return ctx.season_cache[key]
    season = db.scalar(select(Season).where(func.lower(Season.name) == key))
    if season is None:
        season = Season(name=norm(name), year=season_year(name), status="completed")
        db.add(season)
        db.flush()
        audit.log(db, "season", season.id, "import_create", None, audit.snapshot(season), audit_user(ctx))
    ctx.season_cache[key] = season
    return season


def add_ref(db, entity: str, external_id: str, object_id: int) -> None:
    if external_id:
        db.add(ExternalRef(entity=entity, external_id=external_id, object_id=object_id))
        db.flush()