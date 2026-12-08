"""Commentary and chart numbers derived from ball events (pure logic, no database)."""
from app.services.commentary import build_commentary, chart_data, newest_first
from app.services.scoring_engine import Delivery
from tests.test_scoring_engine import D, dots, info, over, play, rules, start


def lines(state, team="Thunder"):
    return [(e.over_label, e.text, e.kind) for e in build_commentary(state, team)]


def texts(state):
    return [e.text for e in build_commentary(state, "Thunder")]


def test_the_example_over_label_and_text():
    s = over(over(start(), 11), 12)                    # two overs gone
    s = play(s, D(bowler=13), D(), D(runs=4))
    label, text, kind = lines(s)[-1]
    assert (label, text, kind) == ("2.3", "Hari to Amit, FOUR", "four")


def test_runs_and_dots():
    s = play(start(), D(), D(runs=1), D(runs=2), D(runs=3), D(runs=5), D(runs=6))
    assert texts(s)[:6] == [
        "Fiaz to Amit, no run", "Fiaz to Amit, 1 run", "Fiaz to Bunty, 2 runs", "Fiaz to Bunty, 3 runs",
        "Fiaz to Amit, 5 runs", "Fiaz to Bunty, SIX"]


def test_wides_no_balls_and_byes():
    s = play(start(), D(extra="wide", x=1), D(extra="wide", x=3), D(extra="noball", x=1, runs=4),
             D(extra="noball", x=3), D(extra="bye", x=2), D(extra="legbye", x=1))
    t = texts(s)
    assert t[0] == "Fiaz to Amit, WIDE, 1 run" and t[1] == "Fiaz to Amit, WIDE, 3 runs"
    assert "NO BALL, FOUR off the bat" in t[2] and not t[2].endswith("[free hit]")
    assert "NO BALL, no run off the bat, plus 2 byes" in t[3] and t[3].endswith("[free hit]")
    assert t[4] == "Fiaz to Amit, BYE, 2 runs [free hit]"          # the free hit lasts until a fair ball
    assert t[5] == "Fiaz to Amit, LEG BYE, 1 run"
    kinds = [k for _, _, k in lines(s)]
    assert kinds[:4] == ["wide", "wide", "noball", "noball"]


def test_wides_are_numbered_like_the_ball_that_will_be_bowled_again():
    s = play(start(), D(extra="wide", x=1), D(), D(), D(extra="wide", x=1))
    assert [l for l, _, _ in lines(s)] == ["0.1", "0.1", "0.2", "0.3"]


def test_free_hit_is_marked():
    s = play(start(), D(extra="noball", x=1), D(runs=6), D(runs=1))
    t = texts(s)
    assert t[1] == "Fiaz to Amit, SIX [free hit]"
    assert not t[2].endswith("[free hit]")


def test_wicket_text_shows_how_and_the_fall_of_wicket():
    s = play(start(), D(runs=1), D(runs=1, wk="run_out", out=2, fld=13))
    assert texts(s)[1] == "Fiaz to Bunty, 1 run. OUT! Bunty run out (Hari) (1-2)"
    s = play(start(), D(wk="bowled"))
    assert texts(s) == ["Fiaz to Amit, no run. OUT! Amit b Fiaz (1-0)"]
    s = play(start(), D(wk="caught", fld=12))
    assert texts(s)[0].endswith("OUT! Amit c Gopal b Fiaz (1-0)")
    s = play(start(), D(wk="caught", fld=11))
    assert texts(s)[0].endswith("OUT! Amit c & b Fiaz (1-0)")
    assert [e.wicket for e in build_commentary(s, "T")] == [True]


def test_retirements_penalties_and_changes_are_notes():
    s = play(start(), D(wk="retired_hurt", out=2), D(new=3), Delivery(swap_batters=True),
             Delivery(extra_type="penalty", extra_runs=5))
    e = build_commentary(s, "Thunder")
    assert [x.text for x in e][0] == "Bunty retires hurt" and e[0].kind == "note" and not e[0].wicket
    assert [x.text for x in e][2:] == ["The batters change ends", "5 penalty runs awarded"]
    s = play(start(), D(wk="retired_out", out=2))
    assert texts(s) == ["Bunty retires out (1-0)"] and build_commentary(s)[0].wicket
    s = play(start(), D(wk="bowled"), D(wk="timed_out", out=3))
    assert texts(s)[1] == "Chetan is timed out (2-0)"
    s = play(start(), D(), Delivery(replace_bowler_id=12), D())
    assert "Bowling change: Gopal takes over from Fiaz" in texts(s)
    assert texts(play(start(), D(), Delivery(extra_type="penalty", extra_runs=1)))[1] == "1 penalty run awarded"


def test_end_of_over_summaries():
    s = over(start(), 11, 1, 4, 0, 0, 0, 0)
    assert texts(s)[-1] == "End of over 1: 5 runs. Thunder 5/0"
    s = over(start(), 11)
    assert texts(s)[-1] == "End of over 1: 0 runs (maiden). Thunder 0/0"
    s = play(start(), D(extra="wide", x=1), D(), D(), D(), D(), D(), D())
    assert texts(s)[-1] == "End of over 1: 1 run. Thunder 1/0"
    s = play(start(), D(), D(), Delivery(replace_bowler_id=12), D(), D(), D(), D())
    assert texts(s)[-1].startswith("End of over 1: 0 runs.") and "maiden" not in texts(s)[-1]
    s = play(start(), D(), D(), D(), D(), D(wk="bowled"))
    s = play(s, D(new=3))
    assert texts(s)[-1] == "End of over 1: 0 runs, 1 wicket (maiden). Thunder 0/1"
    assert [k for _, _, k in lines(s)][-1] == "over"


def test_newest_first_and_innings_numbers():
    s = play(start(), D(), D(runs=1))
    e = build_commentary(s)
    assert [x.seq for x in newest_first(e)] == [2, 1] and {x.innings_no for x in e} == {1}


def test_empty_innings_has_no_commentary():
    assert build_commentary(start()) == []


# ---------------------------------------------------------------- chart numbers
def test_chart_numbers_per_over():
    s = over(start(), 11, 1, 0, 4, 0, 0, 2)                    # 7 runs
    s = play(s, D(runs=6, bowler=12), D(extra="wide", x=1), D(wk="bowled"))   # 7 more, one wicket, 2 balls so far
    c = chart_data([s], {100: "Thunder"})
    one = c["innings"][0]
    assert c["labels"] == [1, 2, 3, 4, 5, 6] and one["label"] == "Thunder"
    assert one["runs"] == [7, 7, None, None, None, None] and one["cum"] == [7, 14, None, None, None, None]
    assert one["wickets"] == [0, 1, 0, 0, 0, 0]
    assert one["crr"][0] == 7.0 and one["crr"][1] == round(14 * 6 / 8, 2) and one["crr"][2] is None


def test_chart_two_innings_super_over_and_empty():
    first = over(start(), 11, 1, 1, 1, 1, 1, 1)
    second = play(start(i=info(innings_no=2, batting_team_id=200, target=7)), D(runs=4))
    c = chart_data([first, second], {100: "Thunder", 200: "Strikers"})
    assert [i["label"] for i in c["innings"]] == ["Thunder", "Strikers"]
    assert c["innings"][0]["cum"][0] == 6 and c["innings"][1]["cum"][0] == 4 and c["innings"][1]["innings_no"] == 2
    so = start(rules(super_over_enabled=True), info(innings_no=3, is_super_over=True))
    assert chart_data([so], {100: "Thunder"})["innings"][0]["label"] == "Thunder (super over)"
    assert chart_data([], {}) == {"labels": [], "innings": []}
    assert chart_data([start()], {})["innings"][0]["cum"] == [None] * 6


def test_chart_counts_penalty_runs_and_ignores_retired_hurt_as_a_wicket():
    s = play(start(), D(wk="retired_hurt", out=2), D(new=3), Delivery(extra_type="penalty", extra_runs=5))
    c = chart_data([s], {100: "T"})["innings"][0]
    assert c["cum"][0] == 5 and c["wickets"][0] == 0