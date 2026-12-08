from app.models import Player
from app.services import audit
from app.services.errors import ValidationError
from app.services.importing.base import ImportContext, RowError, RowResult, norm, parse_date_text, split_name
from app.services.importing.mappers import map_batting, map_bowling, map_role
from app.services.importing.resolve import Resolver, add_ref, audit_user
from app.services.player_service import clean_player

_FILL_FIELDS = ("last_name", "date_of_birth", "age_note", "phone", "batting_style", "bowling_style", "role")


def plan(db, rows, ctx: ImportContext, res: Resolver) -> list[RowResult]:
    out: list[RowResult] = []
    seen_ext: dict[str, int] = {}
    seen_name: dict[str, int] = {}
    for row_no, row in rows:
        r = RowResult(row_no, row)
        out.append(r)
        try:
            _plan_row(r, row, res, seen_ext, seen_name)
        except (RowError, ValidationError) as e:
            r.fail(str(e))
    return out


def _plan_row(r, row, res, seen_ext, seen_name):
    ext = norm(row.get("player_id"))
    full_in = norm(row.get("player_name"))
    if full_in:
        first, last = split_name(full_in)
    else:
        first, last = norm(row.get("first_name")), norm(row.get("last_name"))
    full = f"{first} {last}".strip()
    r.label = full + (f" ({ext})" if ext else "")
    if not first:
        raise RowError("player_name is required.")

    if ext:
        if ext in seen_ext:
            raise RowError(f"Same player_id as row {seen_ext[ext]} in this file.")
        seen_ext[ext] = r.row_no
    else:
        key = full.lower()
        if key in seen_name:
            raise RowError(f"Same name as row {seen_name[key]} and no player_id: cannot tell them apart.")
        seen_name[key] = r.row_no

    bat, w = map_batting(row.get("batting_hand"))
    if w:
        r.warn(w)
    bowl, w = map_bowling(row.get("bowling_style"))
    if w:
        r.warn(w)
    role, w = map_role(row.get("role"))
    if w:
        r.warn(w)
    clean = clean_player({
        "first_name": first, "last_name": last,
        "date_of_birth": parse_date_text(row.get("date_of_birth"), "date_of_birth"),
        "age_note": row.get("age"), "phone": row.get("phone"),
        "batting_style": bat, "bowling_style": bowl, "role": role,
    })

    target = res.player_by_ext(ext) if ext else None
    need_link = False
    if target is None:
        named = res.players_named(full)
        cand = [p for p in named if res.ext_of_player.get(p.id) is None] if ext else named
        if len(cand) == 1:
            target = cand[0]
            need_link = bool(ext)
            if need_link:
                r.warn(f"Matched existing player #{target.id} by name; player_id {ext} linked to them.")
        elif len(cand) > 1:
            raise RowError(f"More than one existing player is named '{full}'; add a player_id to tell them apart.")
        elif named and ext:
            r.warn(f"Another player named '{full}' already exists with a different player_id; creating a separate player.")

    if target is None:
        r.action = "create"
        r.payload = {"fields": clean, "ext": ext}
        return

    fills: dict = {}
    conflicts: list[str] = []
    if (clean["first_name"].lower(), clean["last_name"].lower()) != (target.first_name.lower(), (target.last_name or "").lower()):
        conflicts.append(f"name: kept '{target.full_name}' (file says '{full}')")
    for f in _FILL_FIELDS:
        new, old = clean[f], getattr(target, f)
        if new in (None, ""):
            continue
        if old in (None, ""):
            fills[f] = new
        elif old != new:
            conflicts.append(f"{f}: kept '{old}' (file says '{new}')")
    if conflicts:
        r.warn("Existing data kept, not overwritten - " + "; ".join(conflicts))
    if fills or need_link:
        r.action = "update" if fills else "link"
        r.payload = {"player_id": target.id, "fills": fills, "ext": ext if need_link else ""}
        if fills:
            r.info("Fills blank fields: " + ", ".join(sorted(fills)))


def apply(db, results, ctx: ImportContext) -> None:
    user = audit_user(ctx)
    for r in results:
        if not r.will_save:
            continue
        p = r.payload
        if r.action == "create":
            player = Player(photo_path=None, is_active=True, **p["fields"])
            db.add(player)
            db.flush()
            add_ref(db, "player", p["ext"], player.id)
            audit.log(db, "player", player.id, "import_create", None, audit.snapshot(player), user)
        else:  # update / link
            player = db.get(Player, p["player_id"])
            if p["fills"]:
                old = audit.snapshot(player)
                for k, v in p["fills"].items():
                    setattr(player, k, v)
                db.flush()
                audit.log(db, "player", player.id, "import_update", old, audit.snapshot(player), user)
            add_ref(db, "player", p["ext"], player.id)