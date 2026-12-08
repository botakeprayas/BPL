"""Old imported totals + live ball-by-ball numbers appear together on a player's career."""
from app.models import Ball, HistoricalPlayerStat
from app.services import career_stats
from tests.test_models import make_match_context


def _ball(innings, seq, striker, bowler, **kw):
    data = dict(over_no=0, ball_in_over=seq, legal_ball_flag=True, runs_off_bat=0)
    data.update(kw)
    return Ball(innings_id=innings.id, seq_no=seq, striker_id=striker.id, bowler_id=bowler.id, **data)


def test_historical_and_live_are_combined_per_season(session):
    _, _, match, innings, striker, _, bowler = make_match_context(session)
    session.add(HistoricalPlayerStat(
        player_id=striker.id, season_id=match.season_id, matches=5, batting_innings=5, not_outs=1,
        runs=100, balls=60, highest_score=40, fours=10, sixes=2))
    session.add_all([
        _ball(innings, 1, striker, bowler, runs_off_bat=4),
        _ball(innings, 2, striker, bowler, runs_off_bat=6),
        _ball(innings, 3, striker, bowler, legal_ball_flag=False, extra_type="wide", extra_runs=1),
        _ball(innings, 4, striker, bowler, is_wicket=True, wicket_type="bowled", player_out_id=striker.id),
        _ball(innings, 5, striker, bowler, runs_off_bat=4, is_deleted=True),  # undone ball must be ignored
    ])
    session.commit()

    lines, total = career_stats.career_summary(session, striker.id)
    assert len(lines) == 1
    line = lines[0]
    assert line.source_label == "historical + live"
    assert (line.matches, line.batting_innings, line.not_outs) == (6, 6, 1)   # 5+1 matches, 5+1 innings, still 1 not-out
    assert (line.runs, line.balls, line.fours, line.sixes) == (110, 63, 11, 3)  # wide is not a ball faced
    assert line.highest_score == 40 and total.runs == 110
    assert line.strike_rate == round(110 * 100 / 63, 1) and line.average == round(110 / 5, 1)

    bowl_lines, bowl_total = career_stats.career_summary(session, bowler.id)
    b = bowl_lines[0]
    assert b.source_label == "live"
    assert (b.balls_bowled, b.runs_conceded, b.wickets, b.bowling_innings) == (3, 11, 1, 1)
    assert b.overs == "0.3" and b.economy == 22.0


def test_player_with_no_records_has_empty_career(session):
    _, _, _, _, striker, _, _ = make_match_context(session)
    lines, total = career_stats.career_summary(session, striker.id)
    assert lines == [] and total.runs == 0 and not total.has_batting