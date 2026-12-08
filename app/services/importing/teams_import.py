import re

from app.models import Team
from app.services import audit
from app.services.errors import ValidationError
from app.services.importing.base import ImportContext, RowError, RowResult, norm
from app.services.importing.resolve import Resolver, add_ref, audit_user
from app.services.team_service import clean_team


def plan(db, rows, ctx: ImportContext, res: Resolver) -> list[RowResult]:
    out: list[RowResult] = []
    seen_names: dict[str, int] = {}
    seen_ext: dict[str, int] = {}
    for row_no, row in rows:
        r = RowResult(row_no, row)
        out.append(r)
        try:
            _plan_row(r, row, res, seen_names, seen_ext)
        except (RowError, ValidationError) as e:
            r.fail(str(e))
    return out


def _plan_row(r, row, res, seen_names, seen_ext):
    name = norm(row.get("team_name"))
    ext = norm(row.get("team_id"))
    r.label = name + (f" ({ext})" if ext else "")
    if not name:
        raise RowError("team_name is required.")
    color = norm(row.get("color"))
    if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise RowError("color must look like #0b5d3b.")
    name, short, color = clean_team(name, row.get("short_name"), color)

    key = name.lower()
    if key in seen_names:
        raise RowError(f"Same team name as row {seen_names[key]} in this file.")
    if ext and ext in seen_ext:
        raise RowError(f"Same team_id as row {seen_ext[ext]} in this file.")
    seen_names[key] = r.row_no
    if ext:
        seen_ext[ext] = r.row_no

    by_ext = res.team_by_ext(ext) if ext else None
    by_name = res.team_by_name.get(key)
    if by_ext and by_name and by_ext.id != by_name.id:
        raise RowError(f"team_id {ext} already belongs to '{by_ext.name}', but the name matches a different team.")
    if by_name and not by_ext and ext and res.ext_of_team.get(by_name.id) not in (None, ext):
        raise RowError(f"'{by_name.name}' is already linked to team_id {res.ext_of_team[by_name.id]}, not {ext}.")
    target = by_ext or by_name
    if target is None:
        r.action = "create"
        r.payload = {"name": name, "short_name": short, "color": color, "ext": ext}
        return
    if by_ext and norm(by_ext.name).lower() != key:
        r.warn(f"team_id {ext} is '{by_ext.name}' in the database; kept it (file says '{name}').")
    if ext and not by_ext:
        r.action = "link"
        r.payload = {"team_id": target.id, "ext": ext}
        r.info(f"Existing team '{target.name}' matched by name; team_id {ext} linked.")


def apply(db, results, ctx: ImportContext) -> None:
    for r in results:
        if not r.will_save:
            continue
        p = r.payload
        if r.action == "create":
            team = Team(name=p["name"], short_name=p["short_name"], color=p["color"], is_active=True)
            db.add(team)
            db.flush()
            add_ref(db, "team", p["ext"], team.id)
            audit.log(db, "team", team.id, "import_create", None, audit.snapshot(team), audit_user(ctx))
        elif r.action == "link":
            add_ref(db, "team", p["ext"], p["team_id"])