"""Three scripted innings that print an over-by-over summary and a scorecard.

Run from the project folder:  python scripts/scoring_demo.py
No database needed: it only uses app/services/scoring_engine.py.
"""
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# Load the engine without importing the whole app (it has no database code).
for name, path in (("app", ROOT / "app"), ("app.services", ROOT / "app" / "services")):
    sys.modules.setdefault(name, types.ModuleType(name)).__path__ = [str(path)]

from app.services.scoring_engine import (  # noqa: E402
    Delivery,
    InningsInfo,
    Rules,
    ScoringError,
    apply_ball,
    compute_state,
    match_result,
    scorecard_text,
    undo_last_ball,
)


def D(runs=0, **kw):
    """Shorthand for a delivery: D(4) = four runs off the bat; D(extra_type="wide", extra_runs=1)."""
    return Delivery(runs_off_bat=runs, **kw)


NAMES = {1: "Amit", 2: "Bunty", 3: "Chetan", 4: "Dev", 5: "Esha", 11: "Fiaz", 12: "Gopal", 13: "Hari", 14: "Ishan", 15: "Jay"}
TEAM_A, TEAM_B = (1, 2, 3, 4, 5), (11, 12, 13, 14, 15)


def innings(no, bats, bowls, target=None, xi_bat=None, xi_bowl=None, **kw):
    return InningsInfo(innings_no=no, batting_team_id=100 if bats is TEAM_A else 200,
                       bowling_team_id=200 if bats is TEAM_A else 100, batting_xi=xi_bat or bats,
                       bowling_xi=xi_bowl or bowls, opening_striker_id=(xi_bat or bats)[0],
                       opening_non_striker_id=(xi_bat or bats)[1], opening_bowler_id=(xi_bowl or bowls)[0],
                       target=target, names=NAMES, **kw)


def run(title, rules, info, script, team_name, bowling_name):
    """script: list of overs; each over is a list of Delivery objects (an over may contain extras)."""
    print("=" * 78 + f"\n{title}\n" + "=" * 78)
    state, shown = compute_state(info, rules, []), 0
    for deliveries in script:
        for d in deliveries:
            if isinstance(d, str):  # a note printed in the middle of the script
                print("   >", d)
                continue
            try:
                state, ev = apply_ball(state, d)
            except ScoringError as e:
                print(f"   x rejected: {e}")
                continue
            if ev.is_wicket and ev.wicket_type != "retired_hurt":
                f = state.fall_of_wickets[-1]
                print(f"   W {NAMES[f.batter_id]} {state.batters[f.batter_id].dismissal}  ({f.wicket_no}-{f.runs}, {f.overs} ov)")
            if (state.over_complete or state.finished) and len(state.over_summaries) > shown:
                ov = state.over_summaries[-1]
                maiden = " (maiden)" if ov.maiden else ""
                print(f"Over {ov.number:<2} {NAMES[ov.bowler_id]:<7} {' '.join(ov.labels):<26}"
                      f" {ov.runs:>2} runs{maiden}   -> {state.runs}/{state.wickets} after {state.overs}")
                shown += 1
    print()
    print(scorecard_text(state, team_name, bowling_name))
    print()
    return state


def example_1():
    rules = Rules(overs_per_innings=3, players_per_team=5, wide_runs=1, noball_runs=1, free_hit_on_noball=True,
                  wide_rebowl=True, last_man_batting_allowed=False)
    script = [
        [D(), D(runs=1), D(extra_type="wide", extra_runs=1), D(runs=4), D(extra_type="noball", extra_runs=1),
         D(runs=6), D(extra_type="legbye", extra_runs=1), D(runs=2)],                       # wide, no-ball, free hit six
        [D(wicket_type="bowled", bowler_id=12), D(runs=2, new_batter_id=3), D(runs=1),
         D(runs=5), D(), D(wicket_type="caught", fielder_id=13)],                            # a wicket, overthrows
        [D(runs=1, new_batter_id=4, bowler_id=13), D(runs=2, extra_type="noball", extra_runs=1),
         D(runs=1, wicket_type="run_out", player_out_id=1, fielder_id=12),                  # run out on a free hit
         D(runs=4, new_batter_id=5), D(extra_type="wide", extra_runs=3), D(), D(extra_type="bye", extra_runs=2), D()],
    ]
    return run("EXAMPLE 1: wide, no-ball + free hit, leg bye, overthrows, run out (3 overs, 5 a side)",
               rules, innings(1, TEAM_A, TEAM_B), script, "Thunder XI", "Strikers CC")


def example_2():
    rules = Rules(overs_per_innings=3, players_per_team=3, wide_runs=1, noball_runs=1, free_hit_on_noball=True,
                  wide_rebowl=True, last_man_batting_allowed=True, max_overs_per_bowler=1)
    info = innings(1, TEAM_A, TEAM_B, xi_bat=(1, 2, 3), xi_bowl=(11, 12, 13))
    script = [
        [D(runs=1), D(wicket_type="bowled"), D(runs=2, new_batter_id=3), D(runs=1),
         D(wicket_type="caught", fielder_id=12), D(runs=4)],                                 # last man now bats alone
        ["Over 2: Fiaz tries to bowl again (two in a row), so Gopal bowls:",
         D(bowler_id=11), D(runs=6, bowler_id=12), D(runs=1), D(extra_type="wide", extra_runs=1), D(), D(runs=2), D(runs=1), D()],
        ["Over 3: Fiaz has used his 1 over, so Hari bowls:",
         D(bowler_id=11), D(bowler_id=13), D(), D(wicket_type="bowled")],                     # all out on 3 wickets
    ]
    return run("EXAMPLE 2: last man batting allowed, bowler limits, all out (3 a side, max 1 over each)",
               rules, info, script, "Thunder XI", "Strikers CC")


def example_3():
    rules = Rules(overs_per_innings=2, players_per_team=5, wide_runs=1, noball_runs=1, free_hit_on_noball=True,
                  wide_rebowl=True, last_man_batting_allowed=False)
    first = run("EXAMPLE 3a: first innings, 2 overs", rules, innings(1, TEAM_A, TEAM_B), [
        [D(runs=4), D(runs=1), D(runs=6), D(), D(runs=2), D(runs=1)],
        [D(runs=1, bowler_id=12), D(runs=4), D(extra_type="wide", extra_runs=1), D(wicket_type="bowled"), D(runs=1, new_batter_id=3),
         D(), D(runs=2)],
    ], "Thunder XI", "Strikers CC")
    target = first.runs + 1
    info2 = innings(2, TEAM_B, TEAM_A, target=target)
    state = compute_state(info2, rules, [])
    print("=" * 78 + f"\nEXAMPLE 3b: the chase. Target {target} in 12 balls\n" + "=" * 78)
    balls = []

    def ball(d):
        nonlocal state
        state, ev = apply_ball(state, d, next_seq=max([b.seq_no for b in balls], default=0) + 1)
        balls.append(ev)

    for d in (D(runs=6), D(runs=1), D(runs=4), D(runs=4), D(), D(runs=1)):  # over 1 by Amit
        ball(d)
    print(f"After 1 over: {state.runs}/{state.wickets}. Need {state.required_runs} from {state.balls_left} balls "
          f"(required rate {state.required_rate})")
    ball(D(runs=6, bowler_id=2))
    print(f"Scorer enters a SIX by mistake: {state.runs}/{state.wickets}, need {state.required_runs}. Undo!")
    balls, state, undone = undo_last_ball(info2, rules, balls)
    print(f"   undone ball #{undone.seq_no} ({undone.label}); score back to {state.runs}/{state.wickets}, "
          f"need {state.required_runs}, deleted balls kept: {sum(b.is_deleted for b in balls)}")
    for d in (D(runs=4, bowler_id=2), D(wicket_type="lbw"), D(runs=2, new_batter_id=13), D(runs=2)):
        ball(d)
        ev = balls[-1]
        print(f"   ball {ev.over_no}.{ev.ball_in_over} {ev.label:<4} -> {state.runs}/{state.wickets}"
              + (f", need {state.required_runs} from {state.balls_left}" if not state.finished else ", target reached"))
        if state.finished:
            break
    print()
    print(scorecard_text(state, "Strikers CC", "Thunder XI"))
    res = match_result(rules, first, state, team_names={100: "Thunder XI", 200: "Strikers CC"})
    print(f"\nRESULT: {res.margin_text}  [{res.result_type}]")
    print()


if __name__ == "__main__":
    example_1()
    example_2()
    example_3()