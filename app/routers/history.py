from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_admin
from app.models import HistoricalMatchSummary, Season, Team
from app.templating import templates

router = APIRouter(prefix="/history", dependencies=[Depends(require_admin)])


@router.get("")
def matches(request: Request, season_id: str = "", db: Session = Depends(get_db)):
    sid = int(season_id) if season_id.isdigit() else None
    stmt = select(HistoricalMatchSummary).order_by(
        HistoricalMatchSummary.match_date.desc(), HistoricalMatchSummary.id.desc())
    if sid:
        stmt = stmt.where(HistoricalMatchSummary.season_id == sid)
    return templates.TemplateResponse(request, "history.html", {
        "matches": db.scalars(stmt).all(),
        "teams": {t.id: t for t in db.scalars(select(Team))},
        "seasons": db.scalars(select(Season).order_by(Season.year.desc(), Season.id.desc())).all(),
        "season_names": {s.id: s.name for s in db.scalars(select(Season))},
        "selected": sid, "page_title": "Historical matches",
    })