"""Scoring engine: pure logic, no database. Players 1-5 bat (Amit..Esha), players 11-15 bowl (Fiaz..Jay)."""
from types import SimpleNamespace

import pytest

from app.services.scoring_engine import (
    BallEvent,
    Delivery,
    InningsInfo,
    Rules,
    ScoringError,
    apply_ball,
    compute_state,
    match_result,
    max_wickets,
    scorecard_text,
    undo_last_ball,
    validate_delivery,
)

BAT, BOWL = (1, 2, 3, 4, 5), (11, 12, 13, 14, 15)
NAMES = {1: "Amit", 2: "Bunty", 3: "Chetan", 4: "Dev", 5: "Esha", 11: "Fiaz", 12: "Gopal", 13: "Hari", 14: "Ishan", 15: "Jay"}


def rules(**kw):
    base = dict(overs_per_innings=6, players_per_team=5, wide_runs=1, noball_runs=1, free_hit_on_noball=True,
                wide_rebowl=True, last_man_batting_allowed=False)
    return Rules(**{**base, **kw})


def info(**kw):
    base = dict(innings_no=1, batting_team_id=100, bowling_team_id=200, batting_xi=BAT, bowling_xi=BOWL,
                opening_striker_id=1, opening_non_striker_id=2, opening_bowler_id=11, names=NAMES)
    return InningsInfo(**{**base, **kw})


def start(r=None, i=None):
    r, i = r or rules(), i or info()
    return compute_state(i, r, [])


def D(runs=0, extra=None, x=0, wk=None, out=None, fld=None, bowler=None, new=None):
    return Delivery(runs_off_bat=runs, extra_type=extra or "none", extra_runs=x, wicket_type=wk, player_out_id=out,
                    fielder_id=fld, bowler_id=bowler, new_batter_id=new)


def play(s, *ds):
    for d in ds:
        s, _ = apply_ball(s, d)
    return s


def ball(s, d):
    return apply_ball(s, d)


def dots(s, n):
    return play(s, *[D() for _ in range(n)])


def over(s, bowler, *runs):
    """One full over of 6 legal balls (default all dots) by `bowler`."""
    runs = runs or (0,) * 6
    for i, r in enumerate(runs):
        s, _ = apply_ball(s, D(runs=r, bowler=bowler if i == 0 else None))
    return s


def rejected(s, d, text):
    errs = validate_delivery(s, d)
    assert errs and any(text in e for e in errs), errs
    with pytest.raises(ScoringError, match=text):
        apply_ball(s, d)


# ======================================================================= basic balls
def test_dot_ball_is_a_legal_ball():
    s, ev = ball(start(), D())
    assert (s.runs, s.legal_balls, s.overs, s.balls_in_over) == (0, 1, "0.1", 1)
    assert (ev.legal_ball_flag, ev.over_no, ev.ball_in_over, ev.bowler_id, ev.seq_no) == (True, 0, 1, 11, 1)
    assert s.batters[1].balls == 1 and s.bowlers[11].balls == 1 and s.bowler_id == 11


def test_odd_run_swaps_strike():
    s = play(start(), D(runs=1))
    assert (s.striker_id, s.non_striker_id) == (2, 1)
    assert s.batters[1].runs == 1 and s.batters[1].balls == 1


@pytest.mark.parametrize("runs,swapped", [(0, False), (1, True), (2, False), (3, True), (4, False), (5, True), (6, False)])
def test_strike_rotation_by_runs(runs, swapped):
    s = play(start(), D(runs=runs))
    assert (s.striker_id == 2) is swapped


@pytest.mark.parametrize("runs,fours,sixes", [(4, 1, 0), (6, 0, 1)])
def test_boundaries_are_counted(runs, fours, sixes):
    s = play(start(), D(runs=runs))
    b = s.batters[1]
    assert (b.runs, b.fours, b.sixes, b.strike_rate) == (runs, fours, sixes, runs * 100.0)


def test_overs_text_run_rate_after_22_balls():
    s = start()
    s = over(s, 11, *(1,) * 6)
    s = over(s, 12, *(1,) * 6)
    s = over(s, 13, *(1,) * 6)
    s = play(s, D(1, bowler=14), D(1), D(1), D(1))
    assert (s.legal_balls, s.overs, s.runs, s.run_rate) == (22, "3.4", 22, 6.0)


def test_over_completion_state():
    s = over(start(), 11)
    assert s.over_complete and s.needs_bowler and s.bowler_id is None and s.last_over_bowler_id == 11
    assert (s.overs, s.balls_in_over) == ("1.0", 0)
    assert s.over_summaries[0].complete and len(s.over_summaries) == 1


def test_end_of_over_swaps_strike():
    s = over(start(), 11)
    assert (s.striker_id, s.non_striker_id) == (2, 1)


def test_odd_run_on_last_ball_swaps_twice():
    s = over(start(), 11, 0, 0, 0, 0, 0, 1)
    assert (s.striker_id, s.non_striker_id) == (1, 2)


def test_even_run_on_last_ball_still_swaps_at_over_end():
    s = over(start(), 11, 0, 0, 0, 0, 0, 2)
    assert (s.striker_id, s.non_striker_id) == (2, 1)


def test_second_over_numbering():
    s = over(start(), 11)
    s, ev = ball(s, D(bowler=12))
    assert (ev.over_no, ev.ball_in_over, ev.bowler_id) == (1, 1, 12)
    assert s.over_summaries[1].number == 2


# ======================================================================= wides
def test_wide_is_a_penalty_run_and_not_a_legal_ball():
    s, ev = ball(start(), D(extra="wide", x=1))
    assert (s.runs, s.legal_balls, s.overs, s.extras.wides) == (1, 0, "0.0", 1)
    assert (ev.legal_ball_flag, ev.ball_in_over, ev.label) == (False, 0, "1wd")
    assert s.bowlers[11].runs == 1 and s.bowlers[11].balls == 0 and s.bowlers[11].wides == 1
    assert s.batters[1].balls == 0 and (s.striker_id, s.non_striker_id) == (1, 2)
    assert s.bowler_id == 11 and s.balls_in_over == 0


@pytest.mark.parametrize("extra,swapped", [(1, False), (2, True), (3, False), (4, True), (5, False)])
def test_wide_with_runs_run_rotates_on_runs_beyond_the_penalty(extra, swapped):
    s = play(start(), D(extra="wide", x=extra))
    assert s.runs == extra and s.extras.wides == extra and (s.striker_id == 2) is swapped


def test_wide_penalty_is_configurable():
    r = rules(wide_runs=2)
    s = start(r)
    rejected(s, D(extra="wide", x=1), "at least 2")
    s = play(s, D(extra="wide", x=2), D(extra="wide", x=6))  # wide + boundary
    assert (s.runs, s.extras.wides, s.bowlers[11].runs) == (8, 8, 8)


def test_wide_counts_as_a_ball_when_rebowl_is_off():
    r = rules(wide_rebowl=False)
    s, ev = ball(start(r), D(extra="wide", x=1))
    assert ev.legal_ball_flag and s.legal_balls == 1 and s.bowlers[11].balls == 1
    s = play(s, *[D(extra="wide", x=1) for _ in range(5)])
    assert s.over_complete and s.overs == "1.0" and s.runs == 6


def test_wide_does_not_complete_an_over():
    s = dots(start(), 5)
    s = play(s, D(extra="wide", x=1))
    assert (s.balls_in_over, s.over_complete, s.bowler_id) == (5, False, 11)
    s = play(s, D())
    assert s.over_complete and s.overs == "1.0"


def test_wide_cannot_have_bat_runs_or_less_than_the_penalty():
    s = start()
    rejected(s, D(runs=1, extra="wide", x=1), "cannot score off a wide")
    rejected(s, D(extra="wide", x=0), "at least 1")


def test_dismissals_possible_on_a_wide():
    s = start()
    s = play(s, D(extra="wide", x=1, wk="stumped", fld=13))
    assert s.wickets == 1 and s.legal_balls == 0 and s.batters[1].dismissal == "st Hari b Fiaz"
    assert s.bowlers[11].wickets == 1
    s2 = play(start(), D(extra="wide", x=1, wk="hit_wicket"))
    assert s2.wickets == 1
    for wk in ("bowled", "caught", "lbw"):
        rejected(start(), D(extra="wide", x=1, wk=wk), "cannot be out")


# ======================================================================= no-balls and free hits
def test_no_ball_is_a_penalty_run_and_not_a_legal_ball():
    s, ev = ball(start(), D(extra="noball", x=1))
    assert (s.runs, s.legal_balls, s.extras.noballs) == (1, 0, 1)
    assert not ev.legal_ball_flag and s.bowlers[11].runs == 1 and s.bowlers[11].noballs == 1
    assert s.batters[1].balls == 1  # the batter faced it


def test_no_ball_bat_runs_go_to_the_batter():
    s, ev = ball(start(), D(runs=4, extra="noball", x=1))
    assert (s.runs, s.extras.noballs, s.extras.total) == (5, 1, 1)
    assert (s.batters[1].runs, s.batters[1].fours, s.bowlers[11].runs) == (4, 1, 5)
    assert ev.label == "nb+4" and s.legal_balls == 0


def test_no_ball_gives_a_free_hit_that_ends_on_the_next_fair_ball():
    s, e1 = ball(start(), D(extra="noball", x=1))
    assert s.free_hit_next and not e1.is_free_hit
    s, e2 = ball(s, D())
    assert e2.is_free_hit and not s.free_hit_next
    s, e3 = ball(s, D())
    assert not e3.is_free_hit


def test_free_hit_carries_over_wides_and_no_balls():
    s, evs = start(), []
    for d in (D(extra="noball", x=1), D(extra="wide", x=1), D(extra="noball", x=1), D(), D()):
        s, e = apply_ball(s, d)
        evs.append(e.is_free_hit)
    assert evs == [False, True, True, True, False]


def test_no_free_hit_when_the_rule_is_off():
    s = play(start(rules(free_hit_on_noball=False)), D(extra="noball", x=1))
    assert not s.free_hit_next


@pytest.mark.parametrize("wk", ["bowled", "caught", "lbw", "stumped", "hit_wicket", "obstructing_field"])
def test_only_a_run_out_on_a_free_hit(wk):
    s = play(start(), D(extra="noball", x=1))
    rejected(s, D(wk=wk, out=1), "free hit")


def test_run_out_is_allowed_on_a_free_hit():
    s = play(start(), D(extra="noball", x=1), D(wk="run_out", out=2, fld=12))
    assert s.wickets == 1 and s.batters[2].out


def test_run_out_on_a_no_ball():
    s, ev = ball(start(), D(runs=1, extra="noball", x=1, wk="run_out", out=2, fld=13))
    assert (s.runs, s.wickets, s.legal_balls) == (2, 1, 0)
    assert s.batters[2].dismissal == "run out (Hari)" and s.bowlers[11].wickets == 0
    assert s.batters[1].runs == 1 and s.extras.noballs == 1 and s.free_hit_next
    assert (s.striker_id, s.non_striker_id, s.needs_new_batter) == (None, 1, True)  # one run: ends swapped, Bunty out
    assert not ev.legal_ball_flag and ev.wicket_type == "run_out"


@pytest.mark.parametrize("wk", ["bowled", "caught", "lbw", "stumped", "hit_wicket"])
def test_cannot_be_out_by_the_bowler_off_a_no_ball(wk):
    rejected(start(), D(extra="noball", x=1, wk=wk), "cannot be out")


def test_no_ball_with_byes_splits_the_extras():
    s = play(start(), D(extra="noball", x=2))  # 1 no-ball + 1 bye
    assert (s.runs, s.extras.noballs, s.extras.byes, s.bowlers[11].runs) == (2, 1, 1, 1)
    assert s.striker_id == 2  # the bye was run: odd -> swap


def test_no_ball_penalty_is_configurable():
    r = rules(noball_runs=2)
    rejected(start(r), D(extra="noball", x=1), "at least 2")
    s = play(start(r), D(runs=1, extra="noball", x=2))
    assert (s.runs, s.extras.noballs, s.bowlers[11].runs) == (3, 2, 3)


# ======================================================================= byes, leg byes, overthrows, penalty
def test_byes_go_to_the_team_not_the_batter():
    s = play(start(), D(extra="bye", x=2))
    assert (s.runs, s.extras.byes, s.batters[1].runs, s.batters[1].balls) == (2, 2, 0, 1)
    assert s.bowlers[11].runs == 0 and s.bowlers[11].balls == 1 and s.legal_balls == 1


def test_leg_byes_rotate_on_odd_runs():
    s = play(start(), D(extra="legbye", x=1))
    assert (s.extras.leg_byes, s.striker_id, s.bowlers[11].runs) == (1, 2, 0)


def test_four_byes_do_not_rotate():
    s, ev = ball(start(), D(extra="bye", x=4))
    assert s.striker_id == 1 and ev.label == "4b" and s.batters[1].fours == 0


def test_byes_cannot_have_bat_runs_or_be_zero():
    rejected(start(), D(runs=1, extra="bye", x=1), "not scored off the bat")
    rejected(start(), D(extra="legbye", x=0), "number of byes")


def test_overthrows_off_the_bat_are_credited_to_the_batter():
    s = play(start(), D(runs=5))  # 1 run + 4 overthrows
    b = s.batters[1]
    assert (b.runs, b.fours, s.runs, s.striker_id) == (5, 0, 5, 2)


def test_overthrows_on_byes_and_wides():
    s = play(start(), D(extra="bye", x=5))
    assert (s.extras.byes, s.striker_id, s.batters[1].runs) == (5, 2, 0)
    s = play(start(), D(extra="wide", x=5))  # wide + 4 overthrows
    assert (s.extras.wides, s.bowlers[11].runs, s.striker_id) == (5, 5, 1)


def test_penalty_runs_are_team_runs_only():
    s, ev = ball(start(), D(extra="penalty", x=5))
    assert (s.runs, s.extras.penalty, s.legal_balls, s.striker_id) == (5, 5, 0, 1)
    assert not ev.legal_ball_flag and s.bowlers == {}
    assert s.current_partnership.runs == 0
    rejected(start(), D(runs=1, extra="penalty", x=5), "Penalty runs")


# ======================================================================= wickets
def test_bowled():
    s = play(start(), D(wk="bowled"))
    b = s.batters[1]
    assert (s.wickets, b.out, b.dismissal, b.bowler_id) == (1, True, "b Fiaz", 11)
    assert s.bowlers[11].wickets == 1 and (s.striker_id, s.non_striker_id, s.needs_new_batter) == (None, 2, True)
    assert s.fall_of_wickets[0].wicket_no == 1 and s.fall_of_wickets[0].batter_id == 1
    assert s.partnerships[0].ended_by == "wicket" and s.current_partnership is None
    assert s.legal_balls == 1 and s.balls_in_over == 1


@pytest.mark.parametrize("wk,fielder,text", [
    ("caught", 12, "c Gopal b Fiaz"), ("caught", 11, "c & b Fiaz"), ("lbw", None, "lbw b Fiaz"),
    ("stumped", 13, "st Hari b Fiaz"), ("hit_wicket", None, "hit wicket b Fiaz")])
def test_bowler_credited_dismissals_and_text(wk, fielder, text):
    s = play(start(), D(wk=wk, fld=fielder))
    assert s.batters[1].dismissal == text and s.bowlers[11].wickets == 1


@pytest.mark.parametrize("wk", ["bowled", "caught", "lbw", "stumped", "hit_wicket"])
def test_no_runs_when_out_bowled_caught_lbw_stumped_hit_wicket(wk):
    rejected(start(), D(runs=1, wk=wk), "No runs are scored")


def test_only_the_striker_can_be_out_bowled():
    rejected(start(), D(wk="bowled", out=2), "on strike")


def test_new_batter_is_required_and_takes_the_empty_place():
    s = play(start(), D(wk="bowled"))
    rejected(s, D(), "Choose the new batter")
    s2, ev = ball(s, D(new=3))
    assert (ev.striker_id, ev.non_striker_id) == (3, 2) and s2.batters[3].balls == 1
    assert s2.current_partnership.wicket_no == 2 and s2.current_partnership.batter_ids == (3, 2)


def test_new_batter_must_be_valid():
    s = play(start(), D(wk="bowled"))
    rejected(s, D(new=1), "already out")
    rejected(s, D(new=2), "already at the crease")
    rejected(s, D(new=99), "not in the batting XI")
    rejected(start(), D(new=3), "no empty place")


def test_run_out_credits_runs_but_not_the_bowler():
    s = play(start(), D(runs=1, wk="run_out", out=2, fld=14))
    assert (s.runs, s.wickets, s.bowlers[11].wickets, s.batters[1].runs) == (1, 1, 0, 1)
    assert s.batters[2].dismissal == "run out (Ishan)"
    assert (s.striker_id, s.non_striker_id) == (None, 1)  # Bunty (now on strike after the run) was run out
    assert s.bowlers[11].runs == 1


def test_run_out_must_name_a_batter_at_the_crease():
    rejected(start(), D(wk="run_out"), "which batter")
    rejected(start(), D(wk="run_out", out=3), "which batter")


def test_a_batter_who_is_out_cannot_be_dismissed_again():
    s = play(start(), D(wk="bowled"), D(new=3))
    rejected(s, D(wk="run_out", out=1), "which batter")


def test_obstructing_the_field_is_not_credited_to_the_bowler():
    s = play(start(), D(extra="noball", x=1, wk="obstructing_field", out=1))
    assert s.wickets == 1 and s.batters[1].dismissal == "obstructing the field" and s.bowlers[11].wickets == 0


def test_retired_hurt_is_not_a_wicket_and_the_batter_can_return():
    s = play(start(), D(runs=3))  # Amit 3, strike now with Bunty
    s = play(s, D(wk="retired_hurt", out=2))
    assert (s.wickets, s.legal_balls, s.runs) == (0, 1, 3)
    b = s.batters[2]
    assert (b.out, b.retired_hurt, b.dismissal) == (False, True, "retired hurt") and s.retired_hurt_ids == [2]
    assert s.needs_new_batter and s.partnerships[0].ended_by == "retired_hurt" and s.fall_of_wickets == []
    s = play(s, D(new=3))  # Chetan comes in
    assert s.striker_id == 3 and s.non_striker_id == 1 and 2 in s.available_batters()  # Bunty could still return


def test_retired_hurt_batter_returns_and_keeps_his_score():
    s = play(start(), D(runs=2), D(wk="retired_hurt", out=1))     # Amit retires on 2 (he is still on strike)
    s = play(s, D(new=3))                                           # Chetan joins, faces
    assert s.striker_id == 3
    s = play(s, D(wk="bowled"), D(new=1))                          # Chetan bowled; Amit returns
    assert s.striker_id == 1 and s.batters[1].runs == 2 and not s.batters[1].retired_hurt and s.batters[1].balls == 2
    s = play(s, D(runs=4))
    assert s.batters[1].runs == 6 and s.wickets == 1


def test_retired_out_counts_as_a_wicket_without_bowler_credit():
    s = play(start(), D(wk="retired_out", out=2))
    assert (s.wickets, s.legal_balls, s.bowlers.get(11, SimpleNamespace(wickets=0)).wickets) == (1, 0, 0)
    assert s.batters[2].out and s.batters[2].dismissal == "retired out" and s.fall_of_wickets[0].wicket_type == "retired_out"


def test_timed_out_needs_an_empty_place_and_is_a_wicket_without_a_ball():
    s = start()
    rejected(s, D(wk="timed_out", out=3), "not yet reached")
    s = play(s, D(wk="bowled"), D(wk="timed_out", out=3))
    assert (s.wickets, s.legal_balls) == (2, 1) and s.batters[3].out and s.batters[3].dismissal == "timed out"
    assert s.needs_new_batter and s.batters[3].balls == 0
    s = play(s, D(new=4))
    assert s.striker_id == 4


def test_retirement_rules():
    s = start()
    rejected(s, D(wk="retired_hurt", out=3), "must be at the crease")
    rejected(s, D(wk="retired_hurt", out=1, runs=1), "carries no runs")
    rejected(s, D(wk="retired_out"), "must be at the crease")
    s = play(s, D(wk="bowled"))
    rejected(s, D(wk="retired_hurt", out=2), "Choose the new batter")


def test_wicket_on_the_last_ball_puts_the_new_batter_at_the_non_strikers_end():
    s = dots(start(), 5)
    s = play(s, D(wk="bowled"))
    assert (s.striker_id, s.non_striker_id, s.needs_new_batter, s.needs_bowler) == (2, None, True, True)
    s, ev = ball(s, D(new=3, bowler=12))
    assert (ev.striker_id, ev.non_striker_id) == (2, 3)


# ======================================================================= all out, last man batting
def _all_out(r, xi):
    s = start(r, info(batting_xi=xi))
    s = play(s, D(wk="bowled"))
    for nxt in xi[2:]:
        s = play(s, D(new=nxt, wk="bowled"))
    return s


def test_all_out_is_players_minus_one_wickets():
    s = _all_out(rules(), BAT)
    assert (s.wickets, s.finished, s.end_reason) == (4, True, "all_out")
    assert not s.needs_new_batter and s.batters[2].out is False
    rejected(s, D(), "innings is over")


def test_max_wickets_rule():
    assert max_wickets(rules()) == 4 and max_wickets(rules(last_man_batting_allowed=True)) == 5
    assert max_wickets(rules(), is_super_over=True) == 2
    assert max_wickets(rules(players_per_team=2), is_super_over=True) == 1


def test_last_man_batting_continues_alone_until_the_last_wicket():
    r, xi = rules(players_per_team=3, last_man_batting_allowed=True), (1, 2, 3)
    s = start(r, info(batting_xi=xi))
    s = play(s, D(wk="bowled"), D(new=3, wk="bowled"))
    assert (s.wickets, s.finished, s.striker_id, s.non_striker_id, s.needs_new_batter) == (2, False, 2, None, False)
    s = play(s, D(runs=1))
    assert s.striker_id == 2 and s.runs == 1  # no strike change when batting alone
    s = dots(s, 3)
    assert s.over_complete and s.striker_id == 2  # end of the over: still the same batter
    s = play(s, D(bowler=12), D(wk="bowled"))
    assert (s.wickets, s.finished, s.end_reason) == (3, True, "all_out")


def test_without_last_man_the_innings_ends_when_one_batter_is_left():
    s = _all_out(rules(players_per_team=3), (1, 2, 3))
    assert (s.wickets, s.finished, s.end_reason) == (2, True, "all_out")


# ======================================================================= bowler rules
def test_same_bowler_cannot_bowl_two_overs_in_a_row():
    s = over(start(), 11)
    rejected(s, D(bowler=11), "two in a row")
    s = over(s, 12)
    s = over(s, 11)  # fine after someone else bowled
    assert s.bowlers[11].overs_started == 2


def test_bowler_over_limit():
    r = rules(max_overs_per_bowler=1)
    s = over(over(start(r), 11), 12)
    rejected(s, D(bowler=11), "maximum 1 over")
    s = over(s, 13)
    r2 = rules(max_overs_per_bowler=2)
    s2 = over(over(over(start(r2), 11), 12), 11)
    rejected(over(s2, 12), D(bowler=11), "maximum 2 over")


def test_a_started_over_counts_as_an_over_bowled():
    s = play(start(rules(max_overs_per_bowler=1)), D())  # Fiaz has started his only over
    assert s.bowlers[11].overs_started == 1
    s = dots(s, 5)
    rejected(s, D(bowler=11), "two in a row")


def test_bowler_cannot_change_mid_over():
    s = dots(start(), 2)
    rejected(s, D(bowler=12), "middle of an over")


def test_bowler_must_be_chosen_and_in_the_bowling_xi():
    s = over(start(), 11)
    rejected(s, D(), "Choose the bowler")
    rejected(s, D(bowler=99), "not in the bowling XI")
    assert start(i=info(opening_bowler_id=None)).needs_bowler
    rejected(start(i=info(opening_bowler_id=None)), D(), "Choose the bowler")


def test_first_ball_uses_the_opening_bowler_by_default():
    s, ev = ball(start(), D())
    assert ev.bowler_id == 11


def test_a_rejected_ball_leaves_the_state_untouched():
    s = play(start(), D(runs=1))
    before = compute_state(s.info, s.rules, s.balls)
    with pytest.raises(ScoringError):
        apply_ball(s, D(runs=1, extra="wide", x=1))
    assert s == before


def test_unknown_types_and_negative_runs_are_rejected():
    rejected(start(), D(extra="bogus"), "Unknown extra type")
    rejected(start(), D(wk="exploded"), "Unknown wicket type")
    rejected(start(), D(runs=-1), "negative")
    rejected(start(), D(x=2), "needs an extra type")


# ======================================================================= maidens and stats
def test_six_dots_is_a_maiden():
    s = over(start(), 11)
    assert s.bowlers[11].maidens == 1 and s.over_summaries[0].maiden
    s = over(s, 12)
    assert s.bowlers[12].maidens == 1 and s.bowlers[12].economy == 0.0


def test_a_wide_no_ball_or_bat_run_spoils_a_maiden():
    for d in (D(extra="wide", x=1), D(extra="noball", x=1), D(runs=1)):
        s = dots(start(), 3)
        s = play(s, d)
        s = dots(s, 6 - s.balls_in_over)
        assert s.over_complete and s.bowlers[11].maidens == 0, d


def test_byes_and_leg_byes_still_count_as_a_maiden():
    s = dots(start(), 4)
    s = play(s, D(extra="bye", x=1), D(extra="legbye", x=2))
    assert s.over_complete and s.bowlers[11].maidens == 1 and s.runs == 3


def test_an_unfinished_over_is_not_a_maiden():
    s = dots(start(), 5)
    assert s.bowlers[11].maidens == 0 and not s.over_summaries[0].maiden


def test_bowler_and_batter_stats():
    s = play(start(), D(runs=1), D(runs=4), D(extra="wide", x=1), D(runs=6), D(wk="bowled"))
    bs, bat = s.bowlers[11], s.batters[2]
    assert (bs.balls, bs.runs, bs.wickets, bs.wides, bs.overs, bs.economy) == (4, 12, 1, 1, "0.4", 18.0)
    assert (bat.runs, bat.balls, bat.fours, bat.sixes, bat.strike_rate) == (10, 3, 1, 1, 333.33)


def test_partnerships_per_wicket():
    s = play(start(), D(runs=2), D(extra="wide", x=1), D(extra="bye", x=1), D(wk="bowled"))
    p1 = s.partnerships[0]
    assert (p1.wicket_no, p1.runs, p1.balls, p1.extras, p1.ended_by) == (1, 4, 3, 2, "wicket")
    assert p1.batter_runs == {1: 2, 2: 0}
    s = play(s, D(runs=3, new=3))
    cur = s.current_partnership
    assert (cur.wicket_no, cur.batter_ids, cur.runs, cur.balls, cur.ended_by) == (2, (3, 1), 3, 1, None)
    assert cur.batter_runs[3] == 3


def test_fall_of_wickets():
    s = play(start(), D(runs=2), D(wk="bowled"), D(runs=1, new=3), D(wk="caught", fld=12))
    f1, f2 = s.fall_of_wickets
    assert (f1.wicket_no, f1.runs, f1.batter_id, f1.overs) == (1, 2, 1, "0.2")
    assert (f2.wicket_no, f2.runs, f2.batter_id, f2.overs, f2.wicket_type) == (2, 3, 2, "0.4", "caught")


def test_over_summaries_and_labels():
    s = play(start(), D(runs=1), D(runs=4), D(extra="wide", x=1), D(runs=6), D(wk="bowled"), D(extra="noball", x=1, runs=2, new=3))
    ov = s.over_summaries[0]
    assert ov.labels == ["1", "4", "1wd", "6", "W", "nb+2"] and ov.runs == 15 and ov.wickets == 1 and not ov.complete


# ======================================================================= innings end and chase
def test_innings_ends_when_the_overs_are_done():
    r = rules(overs_per_innings=1)
    s = over(start(r), 11, 1, 0, 0, 0, 0, 0)
    assert (s.finished, s.end_reason, s.overs) == (True, "overs", "1.0")
    rejected(s, D(bowler=12), "innings is over")


def test_wides_do_not_end_the_last_over_unless_wides_are_legal_balls():
    s = dots(start(rules(overs_per_innings=1)), 5)
    s = play(s, D(extra="wide", x=1))
    assert not s.finished
    s = dots(start(rules(overs_per_innings=1, wide_rebowl=False)), 5)
    s = play(s, D(extra="wide", x=1))
    assert s.finished and s.end_reason == "overs"


def test_chase_numbers():
    s = start(i=info(target=11))
    s = play(s, D(runs=4), D(), D(), D(), D(), D())
    assert (s.target, s.required_runs, s.balls_left, s.required_rate) == (11, 7, 30, 1.4)
    assert not s.finished


def test_chase_finished_ends_the_innings_immediately():
    s = start(i=info(target=5))
    s = play(s, D(runs=4))
    assert not s.finished
    s = play(s, D(runs=1))
    assert (s.finished, s.end_reason, s.required_runs, s.legal_balls, s.required_rate) == (True, "target", 0, 2, 0.0)
    rejected(s, D(), "innings is over")


def test_chase_can_be_won_on_extras():
    s = play(start(i=info(target=2)), D(extra="wide", x=1), D(extra="noball", x=1))
    assert s.finished and s.end_reason == "target" and s.legal_balls == 0
    s = play(start(i=info(target=6)), D(extra="penalty", x=5), D(extra="bye", x=1))
    assert s.finished and s.runs == 6


def test_chase_that_falls_short_ends_on_overs():
    r = rules(overs_per_innings=1)
    s = over(start(r, info(target=10)), 11, 1, 0, 0, 0, 0, 0)
    assert (s.finished, s.end_reason, s.required_runs, s.balls_left) == (True, "overs", 9, 0) and s.required_rate is None


# ======================================================================= match result
def _innings(r, no, team, runs_script, target=None, is_so=False):
    """Play an innings whose total is produced with singles/boundaries; returns the (finished) state."""
    i = info(innings_no=no, batting_team_id=team, bowling_team_id=300 - team, target=target, is_super_over=is_so)
    s = start(r, i)
    bowler = 11
    for chunk in runs_script:
        for k, run in enumerate(chunk):
            if s.finished:
                break
            s = play(s, D(runs=run, bowler=bowler if k == 0 else None))
        bowler += 1
    return s


def _finish(s):
    """Burn the remaining balls of the innings with dots (a different bowler every over)."""
    while not s.finished:
        bowler = (12 if s.last_over_bowler_id == 11 else 11) if s.needs_bowler else None
        s = play(s, D(bowler=bowler))
    return s


def test_win_by_runs():
    r = rules(overs_per_innings=1)
    first = _innings(r, 1, 100, [(4, 4, 4, 4, 4, 4)])            # 24
    second = _finish(_innings(r, 2, 200, [(1, 1, 1, 1, 1, 1)], target=first.runs + 1))  # 6 -> falls short
    res = match_result(r, first, second, team_names={100: "Team A", 200: "Team B"})
    assert (res.result_type, res.winner_team_id, res.margin_runs, res.margin_text) == ("win", 100, 18, "Team A won by 18 runs")


def test_win_by_wickets():
    r = rules(overs_per_innings=2)
    first = _finish(_innings(r, 1, 100, [(1, 1, 1, 1, 1, 1)]))   # 6 runs in a 2-over innings
    second = _innings(r, 2, 200, [(4, 4)], target=first.runs + 1)
    assert second.finished and second.end_reason == "target"
    res = match_result(r, first, second, team_names={100: "Team A", 200: "Team B"})
    assert (res.result_type, res.winner_team_id, res.margin_wickets) == ("win", 200, 4)
    assert res.margin_text == "Team B won by 4 wickets"


def test_win_by_one_wicket_text_is_singular():
    r = rules(overs_per_innings=2)
    first = _finish(_innings(r, 1, 100, [(1, 1, 1, 1, 1, 1)]))
    second = start(r, info(innings_no=2, batting_team_id=200, bowling_team_id=100, target=first.runs + 1))
    second = play(second, D(wk="bowled"), D(new=3, wk="bowled"), D(new=4, wk="bowled"), D(runs=6, new=5), D(runs=1))
    assert second.finished and second.wickets == 3
    assert match_result(r, first, second).margin_text.endswith("by 1 wicket")


def _tied_pair(r):
    """Both teams score 6 in a 1-over innings."""
    first = _finish(_innings(r, 1, 100, [(1, 1, 1, 1, 1, 1)]))
    second = _finish(play(start(r, info(innings_no=2, batting_team_id=200, bowling_team_id=100, target=7)),
                          D(runs=1), D(runs=1), D(runs=1), D(runs=1), D(runs=1), D(extra="bye", x=1)))
    assert (first.runs, second.runs) == (6, 6)
    return first, second


def test_tie_without_super_over():
    r = rules(overs_per_innings=1)
    res = match_result(r, *_tied_pair(r))
    assert (res.result_type, res.winner_team_id, res.needs_super_over, res.margin_text) == ("tie", None, False, "Match tied")


def test_tie_with_super_over_enabled_asks_for_one():
    rs = rules(overs_per_innings=1, super_over_enabled=True)
    res = match_result(rs, *_tied_pair(rs))
    assert res.result_type == "tie" and res.needs_super_over and "super over needed" in res.margin_text


def test_super_over_decides_a_tied_match():
    rs = rules(overs_per_innings=1, super_over_enabled=True)
    first, second = _tied_pair(rs)
    so1 = _finish(_innings(rs, 3, 200, [(4, 4, 4, 0, 0, 0)], is_so=True))      # super over: 12
    so2 = _finish(_innings(rs, 4, 100, [(1, 1, 1, 1, 1, 1)], target=so1.runs + 1, is_so=True))
    assert so1.total_overs == 1 and so1.runs == 12
    res = match_result(rs, first, second, super_over=(so1, so2), team_names={200: "Team B"})
    assert (res.result_type, res.winner_team_id) == ("super_over", 200) and "(super over)" in res.margin_text
    so2_tie = _finish(_innings(rs, 4, 100, [(4, 4, 4, 0, 0, 0)], target=so1.runs + 1, is_so=True))
    res = match_result(rs, first, second, super_over=(so1, so2_tie))
    assert res.result_type == "tie" and res.winner_team_id is None


def test_super_over_ends_after_two_wickets():
    rs = rules(super_over_enabled=True)
    s = start(rs, info(innings_no=3, is_super_over=True))
    s = play(s, D(wk="bowled"), D(new=3, wk="bowled"))
    assert s.finished and s.end_reason == "all_out" and s.total_overs == 1


def test_no_result_when_abandoned_or_unfinished():
    r = rules(overs_per_innings=1)
    first = _finish(_innings(r, 1, 100, [(1, 1, 1, 1, 1, 1)]))
    unfinished = play(start(r, info(innings_no=2, batting_team_id=200, bowling_team_id=100, target=7)), D(runs=1))
    assert match_result(r, first, unfinished).result_type == "no_result"
    assert match_result(r, first, None).result_type == "no_result"
    assert match_result(r, first, _finish(unfinished), abandoned=True).result_type == "no_result"


# ======================================================================= undo and replay
def test_undo_restores_the_state_exactly():
    deliveries = [D(runs=1), D(extra="wide", x=1), D(wk="bowled"), D(runs=2, new=3), D(extra="noball", x=1, runs=4), D(),
                  D(), D(), D(bowler=12), D()]
    s, history, balls = start(), [start()], []
    for d in deliveries:
        s, ev = apply_ball(s, d)
        balls.append(ev)
        history.append(s)
    # undo one ball at a time and compare with the state before that ball
    for k in range(len(deliveries), 0, -1):
        balls, s, undone = undo_last_ball(s.info, s.rules, balls)
        assert undone.seq_no == k
        assert s == history[k - 1], f"state differs after undoing ball {k}"
    assert s == start()


def test_undo_soft_deletes_and_keeps_the_ball():
    s, balls = start(), []
    for d in (D(runs=1), D(runs=2)):
        s, ev = apply_ball(s, d)
        balls.append(ev)
    all_balls, s2, undone = undo_last_ball(s.info, s.rules, balls)
    assert len(all_balls) == 2 and all_balls[1].is_deleted and not all_balls[0].is_deleted and undone.runs_off_bat == 2
    assert (s2.runs, s2.legal_balls, len(s2.balls)) == (1, 1, 1)
    all_balls, s3, undone2 = undo_last_ball(s2.info, s2.rules, all_balls)
    assert undone2.seq_no == 1 and all(b.is_deleted for b in all_balls) and s3.runs == 0
    all_balls, s4, nothing = undo_last_ball(s3.info, s3.rules, all_balls)
    assert nothing is None and s4 == s3


def test_undo_of_a_wicket_and_an_over_end_restores_positions_and_flags():
    s, balls = start(), []
    for d in (D(runs=1), D(), D(), D(), D(), D()):
        s, ev = apply_ball(s, d)
        balls.append(ev)
    assert s.over_complete and s.needs_bowler
    balls, s, _ = undo_last_ball(s.info, s.rules, balls)
    assert not s.over_complete and not s.needs_bowler and s.bowler_id == 11 and s.balls_in_over == 5
    s, ev = apply_ball(s, D(wk="bowled"), next_seq=7)  # next_seq = max over ALL stored balls + 1
    assert ev.seq_no == 7 and s.needs_new_batter
    balls = balls + [ev]
    balls, s, _ = undo_last_ball(s.info, s.rules, balls)
    assert not s.batters[2].out and s.wickets == 0 and not s.needs_new_batter


def test_compute_state_ignores_deleted_balls_and_orders_by_seq():
    s, balls = start(), []
    for d in (D(runs=1), D(runs=4), D(runs=2)):
        s, ev = apply_ball(s, d)
        balls.append(ev)
    shuffled = [balls[2], balls[0], balls[1]]
    assert compute_state(s.info, s.rules, shuffled) == s
    from dataclasses import replace
    with_deleted = balls + [replace(balls[0], seq_no=9, runs_off_bat=6, is_deleted=True)]
    assert compute_state(s.info, s.rules, with_deleted) == s


def test_replay_detects_corrupt_data():
    ev = BallEvent(seq_no=1, over_no=0, ball_in_over=1, legal_ball_flag=True, striker_id=2, non_striker_id=1, bowler_id=11)
    with pytest.raises(ScoringError, match="does not match"):
        compute_state(info(), rules(), [ev])
    ok = BallEvent(seq_no=1, over_no=0, ball_in_over=1, legal_ball_flag=True, striker_id=1, non_striker_id=2, bowler_id=11)
    two = BallEvent(seq_no=2, over_no=0, ball_in_over=2, legal_ball_flag=True, striker_id=1, non_striker_id=2, bowler_id=12)
    with pytest.raises(ScoringError, match="middle of an over"):
        compute_state(info(), rules(), [ok, two])


# ======================================================================= misc
def test_rules_from_ruleset_row():
    row = SimpleNamespace(overs_per_innings=8, players_per_team=7, max_overs_per_bowler=2, wide_runs=1, noball_runs=2,
                          free_hit_on_noball=True, wide_rebowl=False, last_man_batting_allowed=True, super_over_enabled=True,
                          points_win=2)
    r = Rules.from_ruleset(row)
    assert (r.overs_per_innings, r.players_per_team, r.noball_runs, r.wide_rebowl, r.last_man_batting_allowed) == (8, 7, 2, False, True)
    assert max_wickets(r) == 7


def test_ball_labels():
    ev = lambda **kw: BallEvent(seq_no=1, over_no=0, ball_in_over=0, legal_ball_flag=True, striker_id=1, non_striker_id=2, bowler_id=11, **kw)
    assert [ev().label, ev(runs_off_bat=4).label, ev(wicket_type="bowled").label, ev(runs_off_bat=1, wicket_type="run_out").label] == [".", "4", "W", "1W"]
    assert [ev(extra_type="wide", extra_runs=3).label, ev(extra_type="legbye", extra_runs=2).label,
            ev(extra_type="penalty", extra_runs=5).label, ev(wicket_type="retired_hurt").label] == ["3wd", "2lb", "5p", "RH"]


def test_available_batters_and_initial_state():
    s = start()
    assert s.available_batters() == [3, 4, 5] and s.needs_bowler and not s.finished and s.run_rate is None
    s = play(s, D(wk="bowled"))
    assert s.available_batters() == [3, 4, 5] and 1 not in s.available_batters()


def test_scorecard_text_mentions_the_key_numbers():
    s = play(start(i=info(target=20)), D(runs=4), D(wk="caught", fld=12), D(new=3, extra="wide", x=1))
    text = scorecard_text(s, "Thunder", "Strikers")
    for needle in ("Thunder  5/1", "c Gopal b Fiaz", "Extras 1", "FoW: 1-4", "Target 20", "Fiaz"):
        assert needle in text, needle