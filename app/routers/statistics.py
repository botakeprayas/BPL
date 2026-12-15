from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Season
from app.services import statistics
from app.templating import templates

router = APIRouter()


def _selected_season(db: Session, season_id: int | None):
    if season_id is not None:
        return db.get(Season, season_id)
    return db.scalars(
        select(Season).order_by(Season.year.desc(), Season.id.desc()).limit(1)
    ).first()


@router.get("/points")
def points_page(request: Request, season_id: int | None = None, db: Session = Depends(get_db)):
    season = _selected_season(db, season_id)
    if not season:
        if season_id is not None:
            raise HTTPException(status_code=404, detail="Season not found")
        return templates.TemplateResponse(request, "points.html", {
            "seasons": [],
            "season": None,
            "page_title": "Points table",
        })
    data = statistics.points_table(db, season.id)
    return templates.TemplateResponse(request, "points.html", {
        "seasons": db.scalars(select(Season).order_by(Season.year.desc())).all(),
        "page_title": "Points table",
        **data,
    })


@router.get("/leaderboards")
def leaderboards_page(request: Request, season_id: int | None = None, min_balls: int = 10,
                      min_overs: float = 1.0, db: Session = Depends(get_db)):
    season = _selected_season(db, season_id)
    if not season:
        if season_id is not None:
            raise HTTPException(status_code=404, detail="Season not found")
        return templates.TemplateResponse(request, "leaderboards.html", {
            "seasons": [],
            "season": None,
            "page_title": "Leaderboards",
            "min_balls": max(0, min_balls),
            "min_overs": max(0.0, min_overs),
        })
    min_balls = max(0, min_balls)
    min_overs = max(0.0, min_overs)
    data = statistics.leaderboards(db, season.id, min_balls=min_balls, min_overs=min_overs)
    return templates.TemplateResponse(request, "leaderboards.html", {
        "seasons": db.scalars(select(Season).order_by(Season.year.desc())).all(),
        "page_title": "Leaderboards",
        **data,
    })


@router.get("/stats/team/{team_id}")
def team_page(team_id: int, request: Request, season_id: int | None = None,
              db: Session = Depends(get_db)):
    season = _selected_season(db, season_id)
    if not season:
        raise HTTPException(status_code=404, detail="No season found")
    data = statistics.team_page(db, team_id, season.id)
    if not data["team"]:
        raise HTTPException(status_code=404, detail="Team not found")
    return templates.TemplateResponse(request, "team_detail.html", {
        "seasons": db.scalars(select(Season).order_by(Season.year.desc())).all(),
        "page_title": f'{data["team"].name} - season',
        **data,
    })
