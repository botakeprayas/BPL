"""Scorecard numbers for the web page, the PDF and the image. PURE: it only reads engine states.

Every figure comes from the replayed ball events (compute_state), never from stored totals, so a
scorecard always agrees with the ball-by-ball record."""
from __future__ import annotations

from datetime import datetime

from app.services.scoring_engine import InningsState


def _team(team_names: dict, tid) -> str:
    return team_names.get(tid, "?")


def innings_title(st: InningsState, team_names: dict) -> str:
    team = _team(team_names, st.info.batting_team_id)
    return team + (" (super over)" if st.info.is_super_over else f" - innings {st.info.innings_no}")


def revision_text(info, rev: dict | None) -> str | None:
    """'Revised: 4 overs, target 24 - rain' from the stored manual revision of that innings."""
    if not rev:
        return None
    parts = []
    if rev.get("overs_limit"):
        parts.append(f"{rev['overs_limit']} overs")
    if rev.get("target"):
        parts.append(f"target {rev['target']}")
    if not parts:
        return None
    reason = f" - {rev['reason']}" if rev.get("reason") else ""
    return "Revised: " + ", ".join(parts) + reason


def innings_cards(states: list[InningsState], team_names: dict, revisions: dict | None = None) -> list[dict]:
    """One dict per innings: batting table, extras, total, fall of wickets, bowling table, partnerships."""
    revisions = revisions or {}
    cards = []
    for st in states:
        info = st.info
        rows = []
        for b in st.batters.values():
            if b.out or b.retired_hurt:
                how = b.dismissal
            else:
                how = "not out" if (st.finished or not b.at_crease) else "batting"
            rows.append({"name": info.names.get(b.player_id, f"#{b.player_id}"), "how": how, "runs": b.runs,
                         "balls": b.balls, "fours": b.fours, "sixes": b.sixes, "sr": b.strike_rate})
        ex = st.extras
        parts = [(p, False) for p in st.partnerships] + ([(st.current_partnership, True)] if st.current_partnership else [])
        cards.append({
            "innings_no": info.innings_no, "title": innings_title(st, team_names),
            "team": _team(team_names, info.batting_team_id), "bowling_team": _team(team_names, info.bowling_team_id),
            "runs": st.runs, "wickets": st.wickets, "overs": st.overs, "total_overs": st.total_overs, "rr": st.run_rate,
            "target": st.target, "batters": rows,
            "did_not_bat": [info.names.get(p, f"#{p}") for p in info.batting_xi if p not in st.batters],
            "extras": {"total": ex.total, "wides": ex.wides, "noballs": ex.noballs, "byes": ex.byes,
                       "leg_byes": ex.leg_byes, "penalty": ex.penalty},
            "fow": [f"{f.wicket_no}-{f.runs} ({info.names.get(f.batter_id, '?')}, {f.overs} ov)" for f in st.fall_of_wickets],
            "bowlers": [{"name": info.names.get(b.player_id, f"#{b.player_id}"), "overs": b.overs, "maidens": b.maidens,
                         "runs": b.runs, "wickets": b.wickets, "econ": b.economy, "wides": b.wides, "noballs": b.noballs}
                        for b in st.bowlers.values()],
            "partnerships": [{"wicket_no": p.wicket_no, "runs": p.runs, "balls": p.balls, "active": active,
                              "names": " & ".join(info.names.get(i, "?") for i in p.batter_ids if i is not None)}
                             for p, active in parts],
            "finished": st.finished, "end_reason": st.end_reason,
            "revision": revision_text(info, revisions.get(info.innings_no)),
        })
    return cards


def top_performers(states: list[InningsState], team_names: dict, limit: int = 3) -> dict:
    """Best batters (runs, then fewer balls) and bowlers (wickets, then fewer runs) of the match.
    Super-over innings are left out so they do not mix with the main match figures."""
    bats, bowls = [], []
    for st in states:
        if st.info.is_super_over:
            continue
        bt, bw = _team(team_names, st.info.batting_team_id), _team(team_names, st.info.bowling_team_id)
        for b in st.batters.values():
            if b.balls or b.runs:
                bats.append({"name": st.info.names.get(b.player_id, f"#{b.player_id}"), "team": bt, "runs": b.runs,
                             "balls": b.balls, "fours": b.fours, "sixes": b.sixes, "sr": b.strike_rate,
                             "not_out": not b.out})
        for b in st.bowlers.values():
            if b.balls:
                bowls.append({"name": st.info.names.get(b.player_id, f"#{b.player_id}"), "team": bw, "wickets": b.wickets,
                              "runs": b.runs, "overs": b.overs, "econ": b.economy, "balls": b.balls})
    bats.sort(key=lambda x: (-x["runs"], x["balls"]))
    bowls.sort(key=lambda x: (-x["wickets"], x["runs"], -x["balls"]))
    return {"batters": bats[:limit], "bowlers": bowls[:limit]}


def score_lines(states: list[InningsState], team_names: dict) -> list[dict]:
    return [{"team": _team(team_names, s.info.batting_team_id), "runs": s.runs, "wickets": s.wickets, "overs": s.overs,
             "no": s.info.innings_no, "super": s.info.is_super_over} for s in states]


def export_data(match: dict, states: list[InningsState], team_names: dict, revisions: dict | None = None,
                generated_at: datetime | None = None) -> dict:
    """Everything the PDF / image / printable page needs, as plain data.
    match = {title, stage, venue, when, status, result, toss, pom, season}"""
    return {
        **match,
        "lines": score_lines(states, team_names),
        "cards": innings_cards(states, team_names, revisions),
        "top": top_performers(states, team_names),
        "generated_at": generated_at or datetime.now(),
    }