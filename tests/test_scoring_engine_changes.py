"""Mid-innings changes in the engine: swap batters, replace the bowler in the middle of an over."""
import pytest

from app.services.scoring_engine import BallEvent, Delivery, ScoringError, apply_ball, compute_state, undo_last_ball
from tests.test_scoring_engine import D, ball, dots, info, over, play, rejected, rules, start


def SWAP():
    return Delivery(swap_batters=True)


def REPLACE(bowler):
    return Delivery(replace_bowler_id=bowler)


def test_swap_batters_mid_over():
    s = play(start(), D())                       # Amit faces a dot
    s, ev = ball(s, SWAP())
    assert (s.striker_id, s.non_striker_id) == (2, 1)
    assert (s.runs, s.legal_balls, s.balls_in_over, s.extras.total) == (0, 1, 1, 0)
    assert (ev.extra_type, ev.extra_runs, ev.legal_ball_flag, ev.label, ev.bowler_id) == ("penalty", 0, False, "chg", 11)
    assert (ev.striker_id, ev.non_striker_id) == (2, 1)
    s = play(s, D(runs=1))
    assert s.batters[2].runs == 1 and s.batters[2].balls == 1 and s.batters[1].balls == 1


def test_swap_batters_between_overs_uses_the_last_bowler():
    s = over(start(), 11)                        # end of over: Bunty is on strike
    assert s.striker_id == 2
    s, ev = ball(s, SWAP())
    assert (s.striker_id, s.non_striker_id, ev.bowler_id, ev.over_no, ev.ball_in_over) == (1, 2, 11, 1, 0)
    assert s.needs_bowler and s.over_complete        # still waiting for the next bowler


def test_swap_does_not_touch_the_score_or_partnership():
    s = play(start(), D(runs=2))
    before = s.current_partnership
    s = play(s, SWAP())
    assert (s.runs, s.current_partnership.runs, s.current_partnership.balls) == (2, before.runs, before.balls)


def test_swap_rules():
    s = play(start(), D(wk="bowled"))
    rejected(s, SWAP(), "Choose the new batter first")
    alone = start(rules(players_per_team=3, last_man_batting_allowed=True), info(batting_xi=(1, 2, 3)))
    alone = play(alone, D(wk="bowled"), D(new=3, wk="bowled"))
    rejected(alone, SWAP(), "not two batters")
    rejected(start(), Delivery(swap_batters=True, runs_off_bat=1), "cannot carry")
    rejected(start(), Delivery(swap_batters=True, replace_bowler_id=12), "one change at a time")
    done = over(start(rules(overs_per_innings=1)), 11)
    rejected(done, SWAP(), "innings is over")
    with pytest.raises(ScoringError, match="No bowler yet"):
        apply_ball(start(i=info(opening_bowler_id=None)), SWAP())


def test_replace_the_bowler_in_the_middle_of_an_over():
    s = play(start(), D(), D(runs=1))             # Fiaz: a dot and a single
    s, ev = ball(s, REPLACE(12))
    assert (ev.bowler_id, ev.extra_type, ev.extra_runs, ev.legal_ball_flag) == (12, "penalty", 0, False)
    assert (s.bowler_id, s.legal_balls, s.runs) == (12, 2, 1)
    s = play(s, D(), D(), D(), D())               # Gopal bowls the other four
    assert s.over_complete and s.overs == "1.0"
    f, g = s.bowlers[11], s.bowlers[12]
    assert (f.balls, f.runs, g.balls, g.runs) == (2, 1, 4, 0)
    assert (f.overs_started, g.overs_started) == (1, 1)
    assert s.over_summaries[0].bowler_id == 11 and s.over_summaries[0].extra_bowler_ids == [12]
    assert s.last_over_bowler_id == 12            # the replacement finished the over: he cannot bowl the next one
    rejected(s, D(bowler=12), "two in a row")
    assert apply_ball(s, D(bowler=11))[0].bowler_id == 11


def test_a_split_over_is_never_a_maiden():
    s = play(start(), D(), D(), REPLACE(12))
    s = dots(s, 4)
    assert s.over_complete and s.over_summaries[0].maiden is False
    assert s.bowlers[11].maidens == 0 and s.bowlers[12].maidens == 0


def test_replace_bowler_rules():
    s = play(start(), D())
    rejected(s, REPLACE(11), "already bowling")
    rejected(s, REPLACE(99), "not in the bowling XI")
    rejected(over(start(), 11), REPLACE(12), "middle of an over")          # between overs: choose the next bowler instead
    rejected(play(over(start(), 11), D(bowler=12)), REPLACE(11), "two in a row")
    limited = rules(max_overs_per_bowler=1)
    s = play(over(start(limited), 11), D(bowler=12))
    rejected(s, REPLACE(11), "two in a row")                                  # bowled the previous over
    s = play(over(over(start(limited), 11), 12), D(bowler=13))
    rejected(s, REPLACE(11), "maximum 1 over")                                # his one over is already used
    rejected(s, Delivery(replace_bowler_id=12, new_batter_id=3), "cannot carry")


def test_replaced_bowler_wickets_and_runs_are_credited_to_the_right_person():
    s = play(start(), D(runs=4), REPLACE(12), D(wk="bowled"))
    assert (s.bowlers[11].runs, s.bowlers[11].wickets, s.bowlers[12].wickets, s.bowlers[12].runs) == (4, 0, 1, 0)
    assert s.batters[1].dismissal == "b Gopal"


def test_undo_restores_a_swap_and_a_bowler_change_exactly():
    deliveries = [D(), D(runs=1), SWAP(), D(), REPLACE(12), D(), D()]
    s, history, balls = start(), [start()], []
    for d in deliveries:
        s, ev = apply_ball(s, d)
        balls.append(ev)
        history.append(s)
    for k in range(len(deliveries), 0, -1):
        balls, s, undone = undo_last_ball(s.info, s.rules, balls)
        assert s == history[k - 1], f"state differs after undoing entry {k}"


def test_replay_accepts_stored_change_entries_and_rejects_nonsense():
    s = play(start(), D(), SWAP(), REPLACE(12), D())
    assert compute_state(s.info, s.rules, s.balls) == s
    bad = BallEvent(seq_no=2, over_no=0, ball_in_over=1, legal_ball_flag=False, striker_id=1, non_striker_id=2,
                    bowler_id=11, extra_type="penalty", extra_runs=0)
    first = BallEvent(seq_no=1, over_no=0, ball_in_over=1, legal_ball_flag=True, striker_id=1, non_striker_id=2, bowler_id=11)
    with pytest.raises(ScoringError, match="Unrecognised change"):
        compute_state(info(), rules(), [first, bad])


def test_a_zero_run_penalty_cannot_be_entered_directly():
    rejected(start(), Delivery(extra_type="penalty", extra_runs=0), "Penalty runs")