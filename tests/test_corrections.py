"""Phase 11: post-match corrections, locking and version history."""
from sqlalchemy import select

from app.models import AuditLog, Ball, Innings, RuleSet
from app.services import career_stats, corrections
from app.services.errors import ValidationError
from app.services.statistics import leaderboards, points_table
from tests.test_models import make_match_context


def _ball(innings, seq, striker, non_striker, bowler, runs=1):
    return Ball(
        innings_id=innings.id,
        seq_no=seq,
        over_no=0,
        ball_in_over=seq,
        legal_ball_flag=True,
        striker_id=striker.id,
        non_striker_id=non_striker.id,
        bowler_id=bowler.id,
        runs_off_bat=runs,
        extra_type="none",
        extra_runs=0,
        is_wicket=False,
    )


def test_edit_ball_recomputes_result_points_leaderboards_and_audit(session):
    team_a, team_b, match, first, striker, non_striker, bowler = make_match_context(session)
    first.opening_striker_id = striker.id
    first.opening_non_striker_id = non_striker.id
    first.opening_bowler_id = bowler.id
    first.status = "completed"
    match.status = "completed"
    match.is_locked = False
    rules = session.get(RuleSet, match.ruleset_id)
    rules.overs_per_innings = 1
    rules.powerplay_overs = 0

    balls = [_ball(first, seq, striker, non_striker, bowler, 0)
             for seq in range(1, 7)]

    second = Innings(
        match_id=match.id,
        innings_no=2,
        batting_team_id=team_b.id,
        bowling_team_id=team_a.id,
        status="completed",
        opening_striker_id=bowler.id,
        opening_non_striker_id=non_striker.id,
        opening_bowler_id=striker.id,
    )
    session.add(second)
    session.flush()
    # The helper bowler must be a valid batter for the second innings.
    second_balls = [_ball(second, seq, bowler, non_striker, striker, 0)
                     for seq in range(1, 7)]
    session.add_all(balls + second_balls)
    match.result_type = "tie"
    match.margin_text = "Match tied"
    match.winner_id = None
    session.commit()

    changed = corrections.edit_ball(
        session,
        match.id,
        balls[0].id,
        {
            "over_no": 0,
            "ball_in_over": 1,
            "legal_ball_flag": True,
            "striker_id": striker.id,
            "non_striker_id": non_striker.id,
            "bowler_id": bowler.id,
            "runs_off_bat": 6,
            "extra_type": "none",
            "extra_runs": 0,
            "wicket_type": None,
            "player_out_id": None,
            "fielder_id": None,
            "is_free_hit": False,
        },
        "Corrected scoring mistake",
        "Admin",
    )
    session.refresh(match)

    assert changed.runs_off_bat == 6
    assert match.status == "completed"
    assert match.winner_id == team_a.id, (match.result_type, match.margin_text)
    assert "6" in (match.margin_text or "")

    table = points_table(session, match.season_id)
    rows = {row.team_id: row for row in table["rows"]}
    assert rows[team_a.id].won == 1
    assert rows[team_a.id].points == 2
    assert rows[team_b.id].lost == 1

    boards = leaderboards(session, match.season_id, min_balls=1)
    assert striker.id in [item["player"].id for item in boards["orange"]]

    lines, _ = career_stats.career_summary(session, striker.id)
    assert lines[0].runs == 6

    audit_rows = session.scalars(
        select(AuditLog).where(AuditLog.entity == "ball", AuditLog.action == "edit")
    ).all()
    assert len(audit_rows) == 1
    assert audit_rows[0].new_json["reason"] == "Corrected scoring mistake"
    assert audit_rows[0].old_json["runs_off_bat"] == 0
    assert audit_rows[0].new_json["runs_off_bat"] == 6

    history = corrections.correction_history(session, match.id)
    assert any(row["action"] == "edit" for row in history)


def test_unlock_lock_and_ball_delete_require_a_reason(session):
    _, _, match, innings, striker, non_striker, bowler = make_match_context(session)
    match.status = "completed"
    match.is_locked = True
    innings.opening_striker_id = striker.id
    innings.opening_non_striker_id = non_striker.id
    innings.opening_bowler_id = bowler.id
    ball = _ball(innings, 1, striker, non_striker, bowler, 4)
    session.add(ball)
    session.commit()

    match = corrections.unlock_match(session, match.id, "Wrong score confirmed", "Admin")
    assert match.is_locked is False

    corrections.delete_ball(
        session, match.id, ball.id, "Duplicate delivery", "Admin",
    )
    session.refresh(ball)
    assert ball.is_deleted is True

    import pytest
    with pytest.raises(ValidationError, match="Give a reason"):
        corrections.lock_match(session, match.id, "x", "Admin")


def test_correct_toss_and_playing_xi_are_audited(session):
    team_a, team_b, match, _, _, _, _ = make_match_context(session)
    match.status = "completed"
    match.is_locked = False
    match.toss_winner_id = team_a.id
    match.toss_decision = "bat"
    session.commit()

    corrections.correct_toss(
        session, match.id, team_b.id, "field",
        "Toss scorecard was wrong",
        "Admin",
    )
    session.refresh(match)
    assert match.toss_winner_id == team_b.id
    assert match.toss_decision == "field"

    row = session.scalars(
        select(AuditLog).where(AuditLog.entity == "match", AuditLog.action == "correct_toss")
    ).one()
    assert row.new_json["reason"] == "Toss scorecard was wrong"
