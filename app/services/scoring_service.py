"""Glue between the pure scoring engine and the database: load an innings, record a ball, undo, start the
next innings, finish the match. Every state change is audit logged and carries a one-time request id."""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models import Ball, Innings, Match, MatchPlayer, Player, RuleSet, ScoringRequest, Team
from app.services import audit, player_service, start_service
from app.services.errors import ValidationError
from app.services.match_status import ensure_transition
from app.services.revisions import clean_revision
from app.services.scoring_engine import (
    BallEvent,
    Delivery,
    InningsInfo,
    InningsState,
    Rules,
    ScoringError,
    apply_ball,
    compute_state,
    match_result,
)

# ----------------------------------------------------------------------------- what the screens offer
BALL_LABELS = {"none": "Normal ball", "wide": "Wide", "noball": "No ball", "bye": "Bye", "legbye": "Leg bye"}
_ALL_BALLS = ("none", "wide", "noball", "bye", "legbye")
WICKET_UI = [  # (type, label, what the form asks for)
    ("bowled", "Bowled", dict(balls=("none",), fielder=False, who=False, runs=False)),
    ("caught", "Caught", dict(balls=("none",), fielder=True, who=False, runs=False)),
    ("lbw", "LBW", dict(balls=("none",), fielder=False, who=False, runs=False)),
    ("run_out", "Run out", dict(balls=_ALL_BALLS, fielder=True, who=True, runs=True)),
    ("stumped", "Stumped", dict(balls=("none", "wide"), fielder=True, who=False, runs=False)),
    ("hit_wicket", "Hit wicket", dict(balls=("none", "wide"), fielder=False, who=False, runs=False)),
    ("obstructing_field", "Obstructing the field", dict(balls=_ALL_BALLS, fielder=False, who=True, runs=False)),
]


@dataclass
class Ctx:
    """Everything the screens need about a match, rebuilt from the stored balls on every request."""
    match: Match
    rules: Rules
    innings: Innings | None
    states: list  # engine state of every started innings, in order
    names: dict
    team_names: dict
    all_innings: list = field(default_factory=list)
    revisions: dict = field(default_factory=dict)  # innings_no -> the manual overs / target change, if any

    @property
    def state(self) -> InningsState | None:
        return self.states[-1] if self.states else None


# ----------------------------------------------------------------------------- Ball row <-> engine event
def to_event(b: Ball) -> BallEvent:
    return BallEvent(
        seq_no=b.seq_no, over_no=b.over_no, ball_in_over=b.ball_in_over, legal_ball_flag=b.legal_ball_flag,
        striker_id=b.striker_id, non_striker_id=b.non_striker_id, bowler_id=b.bowler_id, runs_off_bat=b.runs_off_bat,
        extra_type=b.extra_type, extra_runs=b.extra_runs, wicket_type=b.wicket_type, player_out_id=b.player_out_id,
        fielder_id=b.fielder_id, is_free_hit=b.is_free_hit, is_deleted=b.is_deleted)


def to_row(innings_id: int, ev: BallEvent, user: str) -> Ball:
    return Ball(
        innings_id=innings_id, seq_no=ev.seq_no, over_no=ev.over_no, ball_in_over=ev.ball_in_over,
        legal_ball_flag=ev.legal_ball_flag, striker_id=ev.striker_id, non_striker_id=ev.non_striker_id,
        bowler_id=ev.bowler_id, runs_off_bat=ev.runs_off_bat, extra_type=ev.extra_type, extra_runs=ev.extra_runs,
        is_wicket=ev.is_wicket, wicket_type=ev.wicket_type, player_out_id=ev.player_out_id, fielder_id=ev.fielder_id,
        is_free_hit=ev.is_free_hit, is_deleted=False, created_by=user[:100])


# ----------------------------------------------------------------------------- loading
def _info(db, m: Match, inn: Innings, target, names) -> InningsInfo:
    return InningsInfo(
        innings_no=inn.innings_no, batting_team_id=inn.batting_team_id, bowling_team_id=inn.bowling_team_id,
        batting_xi=tuple(start_service.playing_ids(db, m.id, inn.batting_team_id)),
        bowling_xi=tuple(start_service.playing_ids(db, m.id, inn.bowling_team_id)),
        opening_striker_id=inn.opening_striker_id, opening_non_striker_id=inn.opening_non_striker_id,
        opening_bowler_id=inn.opening_bowler_id, target=target, is_super_over=inn.is_super_over,
        overs_limit=inn.overs_limit, names=names)


def load(db, match_id: int) -> Ctx:
    m = start_service.get_match(db, match_id)
    rules = Rules.from_ruleset(db.get(RuleSet, m.ruleset_id))
    team_names = {t.id: t.name for t in db.scalars(select(Team).where(Team.id.in_((m.team_a_id, m.team_b_id))))}
    names = {p.id: p.full_name for p in db.scalars(
        select(Player).join(MatchPlayer, MatchPlayer.player_id == Player.id).where(MatchPlayer.match_id == m.id))}
    started = [i for i in db.scalars(select(Innings).where(Innings.match_id == m.id).order_by(Innings.innings_no))
               if i.opening_striker_id is not None]
    states: list = []
    revisions = {}
    for idx, inn in enumerate(started):
        target = states[idx - 1].runs + 1 if inn.innings_no in (2, 4) and idx > 0 else None
        if inn.target_override is not None:  # a manual (DLS-free) revision wins
            target = inn.target_override
        rows = db.scalars(select(Ball).where(Ball.innings_id == inn.id).order_by(Ball.seq_no)).all()
        states.append(compute_state(_info(db, m, inn, target, names), rules, [to_event(b) for b in rows]))
        revisions = {i.innings_no: {"overs_limit": i.overs_limit, "target": i.target_override, "reason": i.override_reason}
                 for i in started if i.overs_limit or i.target_override}
    return Ctx(m, rules, started[-1] if started else None, states, names, team_names, started, revisions)


# ----------------------------------------------------------------------------- one-time request ids
def claim(db, match_id: int, request_id: str, action: str) -> bool:
    """False if this request id was already used (double tap / retry). The row commits with the action."""
    if not request_id:
        raise ScoringError("Missing request id. Reload the screen and try again.")
    if db.scalar(select(ScoringRequest.id).where(ScoringRequest.request_id == request_id)) is not None:
        return False
    db.add(ScoringRequest(request_id=request_id, match_id=match_id, action=action))
    try:
        db.flush()
    except IntegrityError:  # two identical requests at the very same moment
        db.rollback()
        return False
    return True


# ----------------------------------------------------------------------------- building a delivery from a button
def _num(text: str) -> int:
    if not text.isdigit():
        raise ScoringError("Invalid button value.")
    return int(text)


def delivery_from_act(act: str, rules: Rules) -> Delivery:
    """'run:4', 'wide:2' (extra runs), 'noball:4:0' (bat runs : byes), 'bye:2', 'legbye:1'."""
    kind, *nums = (act or "").split(":")
    n = [_num(x) for x in nums]
    if kind == "run" and len(n) == 1:
        return Delivery(runs_off_bat=n[0])
    if kind == "wide" and len(n) == 1:
        return Delivery(extra_type="wide", extra_runs=rules.wide_runs + n[0])
    if kind == "noball" and len(n) == 2:
        return Delivery(runs_off_bat=n[0], extra_type="noball", extra_runs=rules.noball_runs + n[1])
    if kind in ("bye", "legbye") and len(n) == 1:
        return Delivery(extra_type=kind, extra_runs=n[0])
    raise ScoringError("Unknown scoring button.")


def wicket_delivery(rules: Rules, wtype: str, out_id, fielder_id, runs: int, ball: str) -> Delivery:
    """A wicket ball. `runs` = runs completed (run out only); `ball` = the kind of delivery it happened on."""
    ui = {t: o for t, _label, o in WICKET_UI}
    if wtype not in ui:
        raise ScoringError("Choose how the batter got out.")
    if ball not in ui[wtype]["balls"]:
        raise ScoringError(f"A batter cannot be out {wtype.replace('_', ' ')} on that kind of ball.")
    d = Delivery(wicket_type=wtype, fielder_id=fielder_id or None,
                 player_out_id=out_id if ui[wtype]["who"] else None)
    runs = runs if ui[wtype]["runs"] else 0
    if ball == "wide":
        d.extra_type, d.extra_runs = "wide", rules.wide_runs + runs
    elif ball == "noball":
        d.extra_type, d.extra_runs, d.runs_off_bat = "noball", rules.noball_runs, runs
    elif ball in ("bye", "legbye"):
        d.extra_type, d.extra_runs = ball, runs
    else:
        d.runs_off_bat = runs
    return d


def attach_selections(ctx: Ctx, d: Delivery, new_batter_id, bowler_id) -> Delivery:
    """The scorer picks the new batter / next bowler on their own screens; they travel with the next ball."""
    st = ctx.state
    if st.needs_new_batter and d.wicket_type != "timed_out":
        d.new_batter_id = new_batter_id
    if st.needs_bowler and st.bowlers:  # the opening bowler of an innings is already known
        d.bowler_id = bowler_id
    return d


# ----------------------------------------------------------------------------- recording, undo
def record(db, ctx: Ctx, d: Delivery, request_id: str, user: str) -> bool:
    """Score one ball (or a swap / bowler change / retirement). False = duplicate request, nothing done.
    Raises ScoringError if the ball is not allowed (the caller rolls back)."""
    m = ctx.match
    if m.status != "live" or ctx.innings is None:
        raise ScoringError("The match is not live.")
    if not claim(db, m.id, request_id, "ball"):
        return False
    next_seq = (db.scalar(select(func.max(Ball.seq_no)).where(Ball.innings_id == ctx.innings.id)) or 0) + 1
    new_state, ev = apply_ball(ctx.state, d, next_seq)
    db.add(to_row(ctx.innings.id, ev, user))
    ctx.states[-1] = new_state
    finalize(db, ctx, user)
    db.commit()
    return True


def undo_last(db, ctx: Ctx, request_id: str, user: str) -> bool:
    """Soft-delete the last ball of the current innings (the table keeps it with is_deleted=True)."""
    m = ctx.match
    if m.status == "completed":
        raise ValidationError("The match is complete. An admin can reopen it to correct the last ball.")
    if m.status not in ("live", "innings_break") or ctx.innings is None:
        raise ValidationError("There is nothing to undo.")
    if not claim(db, m.id, request_id, "undo"):
        return False
    last = db.scalar(select(Ball).where(Ball.innings_id == ctx.innings.id, Ball.is_deleted.is_(False))
                     .order_by(Ball.seq_no.desc()).limit(1))
    if last is None:
        raise ValidationError("There is no ball to undo.")
    audit.log(db, "ball", last.id, "undo", audit.snapshot(last), None, user)
    last.is_deleted = True
    if m.status == "innings_break":  # the undone ball had ended the innings: play resumes
        ensure_transition("innings_break", "live")
        m.status = "live"
    ctx.innings.status = "in_progress"
    db.commit()
    return True


# ----------------------------------------------------------------------------- innings and match end
def complete_match(db, m: Match, res, user: str) -> None:
    old = audit.snapshot(m)
    ensure_transition(m.status, "completed")
    m.status, m.result_type, m.winner_id, m.margin_text = "completed", res.result_type, res.winner_team_id, res.margin_text
    m.is_locked = True
    db.flush()
    audit.log(db, "match", m.id, "complete", old, audit.snapshot(m), user)


def finalize(db, ctx: Ctx, user: str) -> None:
    """If the innings just ended: close it, then go to the innings break or finish the match."""
    m, inn, st = ctx.match, ctx.innings, ctx.state
    if not st.finished or inn.status == "completed":
        return
    inn.status = "completed"
    if inn.innings_no in (1, 3):
        ensure_transition(m.status, "innings_break")
        m.status = "innings_break"
        return
    so = (ctx.states[2], ctx.states[3]) if inn.innings_no == 4 else None
    res = match_result(ctx.rules, ctx.states[0], ctx.states[1], super_over=so, team_names=ctx.team_names)
    if res.needs_super_over:
        ensure_transition(m.status, "innings_break")
        m.status = "innings_break"
        return
    complete_match(db, m, res, user)


def next_innings_plan(ctx: Ctx) -> dict | None:
    """What the innings-break screen offers: 'second' innings, or the two super-over innings."""
    if ctx.match.status != "innings_break" or ctx.innings is None:
        return None
    inn, st = ctx.innings, ctx.state
    kind = {1: "second", 2: "super_over_1", 3: "super_over_2"}.get(inn.innings_no)
    if kind is None:
        return None
    bat, bowl = ((inn.bowling_team_id, inn.batting_team_id) if kind != "super_over_1"
                 else (inn.batting_team_id, inn.bowling_team_id))
    return {"kind": kind, "number": inn.innings_no + 1, "batting_team_id": bat, "bowling_team_id": bowl,
            "target": st.runs + 1 if kind != "super_over_1" else None,
            "overs": ctx.rules.super_over_overs if kind != "second" else ctx.rules.overs_per_innings}


def start_next_innings(db, ctx: Ctx, striker_id: int, non_striker_id: int, bowler_id: int, request_id: str, user: str,
                       overs_limit=None, target=None, reason=None):
    """Start the second innings or a super-over innings. An admin may also give reduced overs and/or a hand-set
    target (with a reason); the router only passes those for admins."""
    plan = next_innings_plan(ctx)
    if plan is None:
        raise ValidationError("There is no innings to start.")
    batting = set(start_service.playing_ids(db, ctx.match.id, plan["batting_team_id"]))
    bowling = set(start_service.playing_ids(db, ctx.match.id, plan["bowling_team_id"]))
    if striker_id == non_striker_id:
        raise ValidationError("The striker and non-striker must be two different players.")
    if striker_id not in batting or non_striker_id not in batting:
        raise ValidationError("Both openers must be from the batting team's playing list.")
    if bowler_id not in bowling:
        raise ValidationError("The opening bowler must be from the bowling team's playing list.")
    if overs_limit is not None or target is not None:
        max_overs = ctx.rules.overs_per_innings if plan["kind"] == "second" else ctx.rules.super_over_overs
        overs_limit, target, reason = clean_revision(
            overs_limit=overs_limit, target=target, reason=reason, chasing=plan["kind"] != "super_over_1",
            max_overs=max_overs)
    else:
        reason = None
    if not claim(db, ctx.match.id, request_id, "next_innings"):
        return None
    m = ctx.match
    old = audit.snapshot(m)
    ensure_transition(m.status, "live")
    inn = Innings(match_id=m.id, innings_no=plan["number"], batting_team_id=plan["batting_team_id"],
                  bowling_team_id=plan["bowling_team_id"], status="in_progress",
                  is_super_over=plan["kind"] != "second", opening_striker_id=striker_id,
                  opening_non_striker_id=non_striker_id, opening_bowler_id=bowler_id,
                  overs_limit=overs_limit, target_override=target, override_reason=reason)
    db.add(inn)
    m.status = "live"
    db.flush()
    audit.log(db, "match", m.id, "start_innings", old, {**audit.snapshot(m), "innings_no": inn.innings_no,
              "striker_id": striker_id, "non_striker_id": non_striker_id, "bowler_id": bowler_id,
              "overs_limit": overs_limit, "target_override": target, "reason": reason}, user)
    db.commit()
    return inn


def set_player_of_match(db, match_id: int, player_id: int, request_id: str, user: str) -> None:
    m = start_service.get_match(db, match_id)
    if m.status != "completed":
        raise ValidationError("Player of the match can be chosen once the match is complete.")
    if db.scalar(select(MatchPlayer.id).where(MatchPlayer.match_id == m.id, MatchPlayer.player_id == player_id)) is None:
        raise ValidationError("Choose a player who played in this match.")
    if not claim(db, m.id, request_id, "pom"):
        return
    old = audit.snapshot(m)
    m.player_of_match_id = player_id
    db.flush()
    audit.log(db, "match", m.id, "player_of_match", old, audit.snapshot(m), user)
    db.commit()


def reopen_match(db, match_id: int, user: str, reason: str | None = None) -> None:
    """ADMIN override: reopen a completed match so its last ball can be corrected. This is the one place a
    completed match goes back to live; it is audit logged."""
    m = start_service.get_match(db, match_id)
    if m.status != "completed":
        raise ValidationError("Only a completed match can be reopened.")
    reason = reason or "Admin reopened the match for correction"
    inn = db.scalars(select(Innings).where(Innings.match_id == m.id).order_by(Innings.innings_no.desc())).first()
    old = audit.snapshot(m)
    m.status, m.result_type, m.winner_id, m.margin_text, m.player_of_match_id = "live", None, None, None, None
    m.is_locked = False
    inn.status = "in_progress"
    db.flush()
    audit.log(db, "match", m.id, "reopen", old, {**audit.snapshot(m), "reason": reason}, user)
    db.commit()


# ----------------------------------------------------------------------------- mid-match substitute
def add_substitute(db, match_id: int, team_id: int, request_id: str, player_id=None, new_player=None,
                   force: bool = False, user: str = "admin") -> Player | None:
    """Adds a player to a team's playing list during the match (can bat, bowl and field).
    Either an existing active player or a brand-new one created on the spot. None = duplicate request."""
    m = start_service.get_match(db, match_id)
    if m.status not in ("live", "innings_break"):
        raise ValidationError("Substitutes can only be added while the match is on.")
    if team_id not in (m.team_a_id, m.team_b_id):
        raise ValidationError("That team is not playing in this match.")
    if not claim(db, m.id, request_id, "substitute"):
        return None
    if player_id:
        player = db.get(Player, player_id)
        if player is None or not player.is_active:
            raise ValidationError("Choose an active player.")
    elif new_player and (new_player.get("first_name") or "").strip():
        player = player_service.create_player(db, new_player, force=force, user=user)  # may raise DuplicateWarning
    else:
        raise ValidationError("Choose a player, or type a name to create a new one.")
    row = db.scalar(select(MatchPlayer).where(MatchPlayer.match_id == m.id, MatchPlayer.player_id == player.id))
    if row is not None and row.team_id != team_id:
        raise ValidationError(f"{player.full_name} is in the other team's list.")
    if row is not None and row.is_playing:
        raise ValidationError(f"{player.full_name} is already playing for this team.")
    order = (db.scalar(select(func.max(MatchPlayer.batting_order)).where(
        MatchPlayer.match_id == m.id, MatchPlayer.team_id == team_id)) or 0) + 1
    if row is None:
        db.add(MatchPlayer(match_id=m.id, team_id=team_id, player_id=player.id, is_substitute=True,
                           is_playing=True, batting_order=order))
    else:
        row.is_playing, row.batting_order = True, order
    db.flush()
    audit.log(db, "match", m.id, "add_substitute", None,
              {"team_id": team_id, "player_id": player.id, "name": player.full_name}, user)
    db.commit()
    return player


# ----------------------------------------------------------------------------- lists for the pick screens
def batter_options(ctx: Ctx) -> list[dict]:
    st = ctx.state
    return [{"id": pid, "name": ctx.names.get(pid, f"#{pid}"), "retired": pid in st.retired_hurt_ids,
             "runs": st.batters[pid].runs if pid in st.batters else 0} for pid in st.available_batters()]


def bowler_options(ctx: Ctx, exclude=None) -> list[dict]:
    st, limit = ctx.state, ctx.rules.max_overs_per_bowler
    out = []
    for pid in st.info.bowling_xi:
        if pid == exclude:
            continue
        b = st.bowlers.get(pid)
        reason = ""
        if pid == st.last_over_bowler_id:
            reason = "bowled the last over"
        elif limit is not None and b is not None and b.overs_started >= limit:
            reason = f"already bowled {limit} over(s)"
        out.append({"id": pid, "name": ctx.names.get(pid, f"#{pid}"), "allowed": not reason, "reason": reason,
                    "overs": b.overs if b else "0.0", "runs": b.runs if b else 0, "wickets": b.wickets if b else 0})
    return out


def fielder_options(ctx: Ctx) -> list[dict]:
    return [{"id": pid, "name": ctx.names.get(pid, f"#{pid}")} for pid in ctx.state.info.bowling_xi]


def summary_lines(ctx: Ctx) -> list[dict]:
    return [{"team": ctx.team_names.get(s.info.batting_team_id, "?"), "runs": s.runs, "wickets": s.wickets,
             "overs": s.overs, "no": s.info.innings_no, "super": s.info.is_super_over} for s in ctx.states]


def match_players(db, match_id: int) -> list[Player]:
    return list(db.scalars(select(Player).join(MatchPlayer, MatchPlayer.player_id == Player.id)
                           .where(MatchPlayer.match_id == match_id, MatchPlayer.is_playing.is_(True))
                           .order_by(Player.first_name, Player.last_name)))