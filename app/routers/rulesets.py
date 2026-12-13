from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import flash, redirect, require_admin
from app.models import RuleSet
from app.services import ValidationError
from app.services import ruleset_service as rules
from app.templating import templates

router = APIRouter(prefix="/rulesets", dependencies=[Depends(require_admin)])


def _form(request, action, title, values, error=None, status=200, usage=None, ruleset_id=None):
    return templates.TemplateResponse(request, "ruleset_form.html", {
        "action": action, "title": title, "v": values, "error": error, "usage": usage,
        "ruleset_id": ruleset_id, "number_fields": rules.NUMBER_FIELDS, "bool_fields": rules.BOOL_FIELDS,
        "presets": rules.PRESETS, "page_title": title,
    }, status_code=status)


def _values_from_row(rs: RuleSet) -> dict:
    return {"name": rs.name, **{f: ("" if getattr(rs, f) is None else getattr(rs, f)) for f in rules.RULE_FIELDS}}


async def _values_from_request(request: Request) -> dict:
    form = await request.form()
    v = {"name": form.get("name", "")}
    for f, _, _ in rules.NUMBER_FIELDS:
        v[f] = form.get(f, "")
    for f, _, _ in rules.BOOL_FIELDS:
        v[f] = bool(form.get(f))
    return v


@router.get("")
def index(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(request, "rulesets.html", {
        "rows": rules.list_rulesets(db), "presets": rules.PRESETS, "page_title": "Rule sets"})


@router.get("/new")
def new_form(request: Request, preset: str = "box_6_5"):
    p = rules.PRESETS.get(preset, rules.PRESETS["custom"])
    values = {"name": "", **dict.fromkeys(rules.RULE_FIELDS, "")}
    values.update({k: ("" if v is None else v) for k, v in p["values"].items()})
    return _form(request, "/rulesets/new", "New rule set", values)


@router.post("/new")
async def create(request: Request, db: Session = Depends(get_db)):
    v = await _values_from_request(request)
    try:
        rs = rules.create_ruleset(db, v)
    except ValidationError as e:
        return _form(request, "/rulesets/new", "New rule set", v, str(e), 400)
    flash(request, f'Rule set "{rs.name}" created.')
    return redirect("/rulesets")


@router.get("/{ruleset_id}/edit")
def edit_form(ruleset_id: int, request: Request, db: Session = Depends(get_db)):
    rs = db.get(RuleSet, ruleset_id)
    if not rs:
        flash(request, "Rule set not found.", "err")
        return redirect("/rulesets")
    return _form(request, f"/rulesets/{rs.id}/edit", f"Edit {rs.name}", _values_from_row(rs),
                 usage=rules.usage(db, rs.id), ruleset_id=rs.id)


@router.post("/{ruleset_id}/edit")
async def edit(ruleset_id: int, request: Request, db: Session = Depends(get_db)):
    v = await _values_from_request(request)
    try:
        rules.update_ruleset(db, ruleset_id, v)
    except ValidationError as e:
        return _form(request, f"/rulesets/{ruleset_id}/edit", "Edit rule set", v, str(e), 400,
                     usage=rules.usage(db, ruleset_id), ruleset_id=ruleset_id)
    flash(request, "Rule set saved.")
    return redirect("/rulesets")


@router.post("/{ruleset_id}/duplicate")
def duplicate(ruleset_id: int, request: Request, db: Session = Depends(get_db)):
    try:
        copy = rules.duplicate_ruleset(db, ruleset_id)
    except ValidationError as e:
        flash(request, str(e), "err")
        return redirect("/rulesets")
    flash(request, f'Copy created: "{copy.name}". You can edit it now.')
    return redirect(f"/rulesets/{copy.id}/edit")


@router.post("/{ruleset_id}/delete")
def delete(ruleset_id: int, request: Request, db: Session = Depends(get_db)):
    try:
        rules.delete_ruleset(db, ruleset_id)
        flash(request, "Rule set deleted.")
    except ValidationError as e:
        flash(request, str(e), "err")
    return redirect("/rulesets")