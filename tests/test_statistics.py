"""Phase 10 derived standings, leaderboards and team summaries."""
import pytest

from app.models import (
    HistoricalMatchSummary,
    HistoricalPlayerStat,
    Match,
    TeamMembership,
)
from app.services import statistics
from app.services.errors import ValidationError
from tests.test_models import (
    make_match_context,
    make_player,
    make_ruleset,
    make_season,
    make_team,
)


def _world(db):
    season = make_season(db, "BPL Phase 10")
    team_a = make_team(db, "Alpha", "ALP")
    team_b = make_team(db, "Bravo", "BRV")
    team_c = make_team(db, "Champions", "CHM")
    rules = make_ruleset(db, "Phase 10 Rules")
    db.commit()
    return season, team_a, team_b, team_c, rules


def test_nrr_hand_calculated_example():
    assert statistics.calculate_nrr(150, 100, 120, 120) == 3.0
    assert statistics.calculate_nrr(80, 60, 100, 60) == -2.0


def test_statistics_pages_explain_when_no_seasons_exist(client):
    for path in ("/points", "/leaderboards"):
        response = client.get(path)
        assert response.status_code == 200
        assert "No seasons yet" in response.text
        assert 'href="/seasons"' in response.text


def test_points_table_uses_match_results_and_configured_points(session):
    season, team_a, team_b, team_c, rules = _world(session)
    rules.points_win, rules.points_tie, rules.points_noresult = 3, 2, 1
    session.add_all([
        Match(season_id=season.id, team_a_id=team_a.id, team_b_id=team_b.id,
              ruleset_id=rules.id, status="completed", result_type="win", winner_id=team_a.id,
              margin_text="Alpha won"),
        Match(season_id=season.id, team_a_id=team_b.id, team_b_id=team_c.id,
              ruleset_id=rules.id, status="completed", result_type="tie",
              margin_text="Match tied"),
        Match(season_id=season.id, team_a_id=team_a.id, team_b_id=team_c.id,
              ruleset_id=rules.id, status="abandoned", result_type="abandoned",
              margin_text="Rain"),
    ])
    session.commit()

    data = statistics.points_table(session, season.id)
    rows = {row.team_id: row for row in data["rows"]}
    assert rows[team_a.id].played == 2
    assert rows[team_a.id].won == 1
    assert rows[team_a.id].no_result == 1
    assert rows[team_a.id].points == 4
    assert rows[team_b.id].tied == 1
    assert rows[team_b.id].points == 2
    assert rows[team_c.id].tied == 1
    assert rows[team_c.id].no_result == 1
    assert rows[team_c.id].points == 3


def test_configurable_tie_breaker_validation(session):
    season = make_season(session, "Tie Season")
    session.commit()
    from app.services.season_service import set_tie_breakers
    with pytest.raises(ValidationError, match="Tie breakers"):
        set_tie_breakers(session, season.id, "nrr,unknown")


def test_leaderboards_combine_historical_and_live_stats(session):
    _, _, match, innings, striker, _, bowler = make_match_context(session)
    session.add(HistoricalPlayerStat(
        player_id=striker.id, season_id=match.season_id, matches=2, batting_innings=2,
        runs=20, balls=15, highest_score=12, fours=2, sixes=1,
    ))
    session.commit()

    data = statistics.leaderboards(session, match.season_id, min_balls=1)
    season = data["season"]
    assert season is not None
    orange_ids = [x["player"].id for x in data["orange"]]
    assert striker.id in orange_ids
    highest_ids = [x["player"].id for x in data["highest"]]
    assert striker.id in highest_ids


def test_team_page_squad_results_and_historical_head_to_head(session):
    season, team_a, team_b, team_c, rules = _world(session)
    player = make_player(session, "Team", "Player")
    session.add(TeamMembership(
        player_id=player.id, team_id=team_a.id, season_id=season.id,
        jersey_no=18, is_captain=True,
        joined_on=season.start_date or __import__("datetime").date(2026, 1, 1),
    ))
    session.add(HistoricalMatchSummary(
        season_id=season.id, match_date=__import__("datetime").date(2025, 1, 10),
        team_a_id=team_a.id, team_b_id=team_b.id, team_a_runs=20, team_a_wickets=2,
        team_a_balls=24, team_b_runs=18, team_b_wickets=3, team_b_balls=24,
        winner_id=team_a.id, result_type="win", margin_text="Alpha won by 2 runs",
    ))
    session.commit()

    data = statistics.team_page(session, team_a.id, season.id)
    assert data["team"].id == team_a.id
    assert data["squad"][0].player.id == player.id
    assert data["head_to_head"][0]["won"] == 1
    assert data["results"][0]["historical"] is True
