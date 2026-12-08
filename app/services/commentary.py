"""Ball-by-ball commentary and chart numbers, DERIVED from an innings' ball events (nothing extra is stored).

The scorer does not record shot direction, so the text never invents one ("cover drive"...)."""
from __future__ import annotations

from dataclasses import dataclass

from app.services.scoring_engine import BOWLER_CREDIT, InningsState, dismissal_text

_DEAD = ("retired_hurt", "retired_out", "timed_out")


@dataclass
class Entry:
    innings_no: int
    over_label: str  # '2.3' for a ball, '' for a note
    text: str
    kind: str  # dot | runs | four | six | wide | noball | bye | wicket | over | note
    runs: int = 0
    wicket: bool = False
    seq: int = 0


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def build_commentary(state: InningsState, team_name: str = "") -> list[Entry]:
    """Chronological commentary for one innings (use newest_first() to show it)."""
    info, rules = state.info, state.rules
    nm = lambda pid: info.names.get(pid, f"#{pid}") if pid is not None else "?"  # noqa: E731
    out: list[Entry] = []
    runs = wkts = 0
    over_runs = over_wkts = over_charged = 0
    over_open = split = False
    prev_bowler = None

    for ev in state.balls:
        total = ev.runs_off_bat + ev.extra_runs
        base = dict(innings_no=info.innings_no, seq=ev.seq_no)
        # ---- 0-run penalty entries are corrections: swap batters / bowler change
        if ev.extra_type == "penalty" and ev.extra_runs == 0:
            if over_open and prev_bowler is not None and ev.bowler_id != prev_bowler:
                out.append(Entry(over_label="", text=f"Bowling change: {nm(ev.bowler_id)} takes over from {nm(prev_bowler)}",
                                 kind="note", **base))
                prev_bowler, split = ev.bowler_id, True
            else:
                out.append(Entry(over_label="", text="The batters change ends", kind="note", **base))
            continue
        # ---- dead-ball entries
        if ev.extra_type == "penalty":
            runs += ev.extra_runs
            out.append(Entry(over_label="", text=f"{_plural(ev.extra_runs, 'penalty run')} awarded", kind="note",
                             runs=ev.extra_runs, **base))
            continue
        if ev.wicket_type in _DEAD:
            who = nm(ev.player_out_id)
            if ev.wicket_type == "retired_hurt":
                text = f"{who} retires hurt"
            else:
                wkts += 1
                text = (f"{who} retires out" if ev.wicket_type == "retired_out" else f"{who} is timed out") + f" ({wkts}-{runs})"
            out.append(Entry(over_label="", text=text, kind="note", wicket=ev.wicket_type != "retired_hurt", **base))
            continue
        # ---- a delivery
        over_open, prev_bowler = True, ev.bowler_id
        et, bat, ex = ev.extra_type, ev.runs_off_bat, ev.extra_runs
        label = f"{ev.over_no}.{ev.ball_in_over if ev.legal_ball_flag else ev.ball_in_over + 1}"
        if et == "wide":
            body, kind = f"WIDE, {_plural(ex, 'run')}", "wide"
        elif et == "noball":
            part = "FOUR" if bat == 4 else "SIX" if bat == 6 else (_plural(bat, "run") if bat else "no run")
            excess = max(ex - rules.noball_runs, 0)
            body = f"NO BALL, {part} off the bat" + (f", plus {_plural(excess, 'bye')}" if excess else "")
            kind = "noball"
        elif et in ("bye", "legbye"):
            body, kind = f"{'BYE' if et == 'bye' else 'LEG BYE'}, {_plural(ex, 'run')}", "bye"
        elif bat == 4:
            body, kind = "FOUR", "four"
        elif bat == 6:
            body, kind = "SIX", "six"
        elif bat == 0:
            body, kind = "no run", "dot"
        else:
            body, kind = _plural(bat, "run"), "runs"
        runs += total
        charged = bat + (ex if et == "wide" else min(ex, rules.noball_runs) if et == "noball" else 0)
        over_runs += total
        over_charged += charged
        text = f"{nm(ev.bowler_id)} to {nm(ev.striker_id)}, {body}"
        wicket = False
        if ev.wicket_type is not None:
            wkts += 1
            over_wkts += 1
            wicket, kind = True, "wicket"
            how = dismissal_text(info, ev.wicket_type, ev.bowler_id if ev.wicket_type in BOWLER_CREDIT else None, ev.fielder_id)
            text += f". OUT! {nm(ev.player_out_id)} {how} ({wkts}-{runs})"
        if ev.is_free_hit:
            text += " [free hit]"
        out.append(Entry(over_label=label, text=text, kind=kind, runs=total, wicket=wicket, **base))
        # ---- end of an over
        if ev.legal_ball_flag and ev.ball_in_over == 6:
            parts = [_plural(over_runs, "run")]
            if over_wkts:
                parts.append(_plural(over_wkts, "wicket"))
            tail = " (maiden)" if over_charged == 0 and not split else ""
            out.append(Entry(over_label="", kind="over", seq=ev.seq_no, innings_no=info.innings_no,
                             text=f"End of over {ev.over_no + 1}: {', '.join(parts)}{tail}. {team_name or 'Score'} {runs}/{wkts}"))
            over_runs = over_wkts = over_charged = 0
            over_open = split = False
    return out


def newest_first(entries: list[Entry]) -> list[Entry]:
    """Newest ball on top; an over summary sits above the last ball of its over."""
    return list(reversed(entries))


def chart_data(states: list[InningsState], team_names: dict) -> dict:
    """Numbers for the worm, run-rate and runs-per-over charts (one series per innings, per over)."""
    max_overs = max((s.total_overs for s in states), default=0)
    series = []
    for s in states:
        runs: dict[int, int] = {}
        balls: dict[int, int] = {}
        wkts: dict[int, int] = {}
        for ev in s.balls:
            o = ev.over_no
            runs[o] = runs.get(o, 0) + ev.runs_off_bat + ev.extra_runs
            balls[o] = balls.get(o, 0) + (1 if ev.legal_ball_flag else 0)
            if ev.wicket_type is not None and ev.wicket_type != "retired_hurt":
                wkts[o] = wkts.get(o, 0) + 1
        last = max(runs) if runs else -1
        per_over, cum, crr, wk = [], [], [], []
        total = faced = 0
        for o in range(max_overs):
            if o <= last:
                total += runs.get(o, 0)
                faced += balls.get(o, 0)
                per_over.append(runs.get(o, 0))
                cum.append(total)
                crr.append(round(total * 6 / faced, 2) if faced else None)
                wk.append(wkts.get(o, 0))
            else:
                per_over.append(None)
                cum.append(None)
                crr.append(None)
                wk.append(0)
        name = team_names.get(s.info.batting_team_id, "?")
        series.append({"label": name + (" (super over)" if s.info.is_super_over else ""), "innings_no": s.info.innings_no,
                       "runs": per_over, "cum": cum, "crr": crr, "wickets": wk})
    return {"labels": list(range(1, max_overs + 1)), "innings": series}