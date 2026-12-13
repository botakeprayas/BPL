"""Cricket scoring engine for box cricket. PURE PYTHON: no database, no web framework.

An innings is described by `InningsInfo`, its rules by `Rules` (built from the RuleSet row) and its
deliveries by `BallEvent`s (the immutable ball events stored in the `balls` table). Everything a
scorecard shows is DERIVED by replaying the non-deleted balls in seq_no order (`compute_state`).

    state = compute_state(info, rules, balls)              # rebuild from stored balls
    errors = validate_delivery(state, delivery)            # check a proposed ball (list of messages)
    state, event = apply_ball(state, delivery, next_seq)   # score a ball (raises ScoringError if illegal)
    balls, state, undone = undo_last_ball(info, rules, balls)   # soft-delete the last ball and recompute

Conventions for a stored BallEvent (they match the `balls` table):
* over_no is 0-based. ball_in_over = legal balls of that over completed after this delivery.
* extra_runs is the TOTAL extras on the ball, including the penalty:
    wide    -> wide_runs penalty + any runs run/overthrown off it (all counted as wides)
    noball  -> noball_runs penalty (+ byes run off it, counted as byes); bat runs go in runs_off_bat
    bye / legbye -> the runs run; penalty -> penalty runs (5 etc.; not a delivery)
* runs_off_bat includes overthrows that came off the bat (1 run + 4 overthrows = 5).
* Retirements, time-outs and penalty runs are "dead ball" events: they use the current bowler, are not
  legal balls and do not change the over or the strike. 'retired_hurt' is not a wicket (the batter may
  return); it is stored with is_wicket=True because the table requires a wicket_type for it.
* A fours/sixes count is runs_off_bat == 4 / 6 (the table has no boundary flag yet).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

EXTRA_TYPES = ("none", "wide", "noball", "bye", "legbye", "penalty")
BOWLER_CREDIT = ("bowled", "caught", "lbw", "stumped", "hit_wicket")
DEAD_WICKETS = ("retired_hurt", "retired_out", "timed_out")
WICKET_TYPES = BOWLER_CREDIT + ("run_out", "obstructing_field") + DEAD_WICKETS
# dismissals that are possible on each kind of delivery
_ALLOWED_ON = {
    "bowled": ("none",), "caught": ("none",), "lbw": ("none",),
    "stumped": ("none", "wide"), "hit_wicket": ("none", "wide"),
    "run_out": ("none", "wide", "noball", "bye", "legbye"),
    "obstructing_field": ("none", "wide", "noball", "bye", "legbye"),
}
_FREE_HIT_BLOCKED = ("bowled", "caught", "lbw", "stumped", "hit_wicket", "obstructing_field")


class ScoringError(ValueError):
    """A proposed ball breaks a rule. The message is meant for the scorer."""


# ===================================================================== input types
@dataclass(frozen=True)
class Rules:
    """Tournament rules used by the engine. Build with Rules.from_ruleset(row): nothing is hardcoded."""
    overs_per_innings: int
    players_per_team: int
    wide_runs: int
    noball_runs: int
    free_hit_on_noball: bool
    wide_rebowl: bool  # True: a wide is not a legal ball (re-bowled). False: it counts as one of the 6 balls
    last_man_batting_allowed: bool
    max_overs_per_bowler: int | None = None
    super_over_enabled: bool = False
    # The RuleSet table has no columns for these two yet; the usual super-over format is used.
    super_over_overs: int = 1
    super_over_max_wickets: int = 2

    @classmethod
    def from_ruleset(cls, rs) -> "Rules":
        return cls(
            overs_per_innings=rs.overs_per_innings, players_per_team=rs.players_per_team,
            wide_runs=rs.wide_runs, noball_runs=rs.noball_runs, free_hit_on_noball=rs.free_hit_on_noball,
            wide_rebowl=rs.wide_rebowl, last_man_batting_allowed=rs.last_man_batting_allowed,
            max_overs_per_bowler=rs.max_overs_per_bowler, super_over_enabled=rs.super_over_enabled)


def max_wickets(rules: Rules, is_super_over: bool = False) -> int:
    """Wickets that end the innings: players-1 (one batter left has no partner), or all players when
    'last man batting allowed' is on. A super over also stops at super_over_max_wickets."""
    base = rules.players_per_team if rules.last_man_batting_allowed else rules.players_per_team - 1
    return min(base, rules.super_over_max_wickets) if is_super_over else base


@dataclass(frozen=True)
class InningsInfo:
    innings_no: int
    batting_team_id: int
    bowling_team_id: int
    batting_xi: tuple
    bowling_xi: tuple
    opening_striker_id: int
    opening_non_striker_id: int
    opening_bowler_id: int | None = None
    target: int | None = None  # 2nd innings: runs needed to WIN (first innings total + 1)
    is_super_over: bool = False
    overs_limit: int | None = None  # reduced overs for THIS innings (rain etc.); None = the rule set's overs
    names: dict = field(default_factory=dict, compare=False)  # player_id -> display name


@dataclass(frozen=True)
class BallEvent:
    seq_no: int
    over_no: int
    ball_in_over: int
    legal_ball_flag: bool
    striker_id: int
    non_striker_id: int | None
    bowler_id: int
    runs_off_bat: int = 0
    extra_type: str = "none"
    extra_runs: int = 0
    wicket_type: str | None = None
    player_out_id: int | None = None
    fielder_id: int | None = None
    is_free_hit: bool = False
    is_deleted: bool = False

    @property
    def is_wicket(self) -> bool:
        return self.wicket_type is not None

    @property
    def label(self) -> str:
        """Short text for over-by-over displays: '.', '1', '4', 'W', '1wd', 'nb+4', '2b', '2lb'."""
        et, bat, ex = self.extra_type, self.runs_off_bat, self.extra_runs
        if self.wicket_type in ("retired_hurt", "retired_out", "timed_out"):
            return {"retired_hurt": "RH", "retired_out": "RO", "timed_out": "TO"}[self.wicket_type]
        if et == "penalty":
            return f"{ex}p" if ex else "chg"  # 0 penalty runs = a swap-batters / replace-bowler entry
        text = {"wide": f"{ex}wd", "noball": "nb" + (f"+{bat}" if bat else ""), "bye": f"{ex}b",
                "legbye": f"{ex}lb"}.get(et, str(bat) if bat else ".")
        if self.is_wicket:
            return "W" if text == "." else (text + "W" if et == "none" else text + "+W")
        return text


@dataclass
class Delivery:
    """A proposed ball, as the scorer enters it. The engine fills in who is on strike, the over and the flags."""
    runs_off_bat: int = 0
    extra_type: str = "none"
    extra_runs: int = 0
    wicket_type: str | None = None
    player_out_id: int | None = None  # who is out (required for run out / obstructing / retirements / time out)
    fielder_id: int | None = None
    bowler_id: int | None = None  # required for the first ball of every over; the opening bowler is the default for ball 1
    new_batter_id: int | None = None  # required when the previous ball left an empty place at the crease
    swap_batters: bool = False  # correction: the batters change ends (nothing else may be set)
    replace_bowler_id: int | None = None  # the bowler cannot finish the over (injury): this player does


# ===================================================================== output types
@dataclass
class BatterStat:
    player_id: int
    runs: int = 0
    balls: int = 0
    fours: int = 0
    sixes: int = 0
    out: bool = False
    retired_hurt: bool = False
    at_crease: bool = True
    dismissal: str = ""
    wicket_type: str | None = None
    bowler_id: int | None = None
    fielder_id: int | None = None

    @property
    def strike_rate(self):
        return round(self.runs * 100 / self.balls, 2) if self.balls else None

    @property
    def status(self) -> str:
        return "out" if self.out else "retired hurt" if self.retired_hurt else "not out"


@dataclass
class BowlerStat:
    player_id: int
    balls: int = 0  # legal balls
    runs: int = 0  # charged to the bowler: bat runs + wides + no-ball penalties (not byes/leg byes)
    wickets: int = 0
    maidens: int = 0
    wides: int = 0  # number of wide deliveries
    noballs: int = 0  # number of no-ball deliveries
    overs_started: int = 0

    @property
    def overs(self) -> str:
        return overs_text(self.balls)

    @property
    def economy(self):
        return round(self.runs * 6 / self.balls, 2) if self.balls else None


@dataclass
class Extras:
    wides: int = 0
    noballs: int = 0
    byes: int = 0
    leg_byes: int = 0
    penalty: int = 0

    @property
    def total(self) -> int:
        return self.wides + self.noballs + self.byes + self.leg_byes + self.penalty


@dataclass
class Partnership:
    wicket_no: int  # the wicket this partnership belongs to (1 = opening partnership)
    batter_ids: tuple
    runs: int = 0  # bat runs + extras scored while they batted together (penalty runs excluded)
    balls: int = 0  # legal balls
    batter_runs: dict = field(default_factory=dict)
    extras: int = 0
    ended_by: str | None = None  # None = still together


@dataclass
class FallOfWicket:
    wicket_no: int
    runs: int  # team score when the wicket fell
    batter_id: int
    overs: str
    wicket_type: str


@dataclass
class OverSummary:
    number: int  # 1-based
    bowler_id: int
    runs: int = 0
    wickets: int = 0
    labels: list = field(default_factory=list)
    maiden: bool = False
    complete: bool = False
    extra_bowler_ids: list = field(default_factory=list)  # bowlers who took over part of this over

@dataclass
class InningsState:
    info: InningsInfo
    rules: Rules
    balls: tuple  # the active (non-deleted) balls in seq_no order
    runs: int
    wickets: int
    legal_balls: int
    overs: str
    run_rate: float | None
    extras: Extras
    striker_id: int | None
    non_striker_id: int | None
    needs_new_batter: bool
    bowler_id: int | None  # bowler of the over in progress
    last_over_bowler_id: int | None
    needs_bowler: bool  # the next ball starts a new over
    balls_in_over: int
    over_complete: bool  # the last ball finished an over
    free_hit_next: bool
    batters: dict
    bowlers: dict
    partnerships: list  # finished partnerships
    current_partnership: Partnership | None
    fall_of_wickets: list
    over_summaries: list
    retired_hurt_ids: list
    finished: bool
    end_reason: str | None  # 'overs' | 'all_out' | 'target'
    target: int | None
    required_runs: int | None
    required_rate: float | None
    balls_left: int
    total_overs: int

    def available_batters(self) -> list:
        """XI players who could come in: not out and not at the crease (retired-hurt batters included)."""
        at = {self.striker_id, self.non_striker_id}
        return [p for p in self.info.batting_xi if p not in at and not (p in self.batters and self.batters[p].out)]


# ===================================================================== helpers
def overs_text(legal_balls: int) -> str:
    return f"{legal_balls // 6}.{legal_balls % 6}"


def _name(info: InningsInfo, pid) -> str:
    return info.names.get(pid, f"#{pid}") if pid is not None else "?"


def _dismissal_text(info, wt, bowler_id, fielder_id) -> str:
    b, f = _name(info, bowler_id), _name(info, fielder_id)
    return {
        "bowled": f"b {b}", "lbw": f"lbw b {b}", "hit_wicket": f"hit wicket b {b}",
        "caught": f"c & b {b}" if fielder_id == bowler_id and fielder_id is not None else f"c {f} b {b}",
        "stumped": f"st {f} b {b}", "run_out": f"run out ({f})" if fielder_id is not None else "run out",
        "obstructing_field": "obstructing the field", "timed_out": "timed out",
        "retired_out": "retired out", "retired_hurt": "retired hurt",
    }[wt]
dismissal_text = _dismissal_text  # public name: commentary and scorecards use it

def _legal(rules: Rules, extra_type: str) -> bool:
    if extra_type == "wide":
        return not rules.wide_rebowl
    return extra_type in ("none", "bye", "legbye")


# ===================================================================== replay
class _Replay:
    """Replays ball events into a scorecard. Used by compute_state; raises ScoringError on corrupt data."""

    def __init__(self, info: InningsInfo, rules: Rules):
        self.info, self.rules = info, rules
        self.total_overs = info.overs_limit or (rules.super_over_overs if info.is_super_over else rules.overs_per_innings)
        self.max_wkts = max_wickets(rules, info.is_super_over)
        self.striker, self.non_striker = info.opening_striker_id, info.opening_non_striker_id
        self.pending: str | None = None  # 'striker' | 'non_striker' = a place waiting for a new batter
        self.alone = False  # last man batting on his own
        self.batters = {self.striker: BatterStat(self.striker), self.non_striker: BatterStat(self.non_striker)}
        self.bowlers: dict = {}
        self.runs = self.wickets = self.legal = self.deliveries = 0
        self.extras = Extras()
        self.free_hit = False
        self.over_open, self.over_legal, self.over_charged = False, 0, 0
        self.over_split = False  # a second bowler finished the over: no maiden for anyone
        self.bowler = self.last_over_bowler = None
        self.over_summaries: list = []
        self.closed: list = []
        self.part = Partnership(1, (self.striker, self.non_striker), batter_runs={self.striker: 0, self.non_striker: 0})
        self.fow: list = []
        self.finished, self.end_reason = False, None

    # ---- small helpers
    def _bowler(self, pid) -> BowlerStat:
        return self.bowlers.setdefault(pid, BowlerStat(pid))

    def _close_partnership(self, reason: str) -> None:
        if self.part is not None:
            self.part.ended_by = reason
            self.closed.append(self.part)
            self.part = None

    def _maybe_start_partnership(self) -> None:
        if self.part is None and self.striker is not None and (self.non_striker is not None or self.alone):
            ids = (self.striker, self.non_striker)
            self.part = Partnership(self.wickets + 1, ids, batter_runs={i: 0 for i in ids if i is not None})

    def _arrive(self, pid, slot: str) -> None:
        if pid is None or (self.info.batting_xi and pid not in self.info.batting_xi):
            raise ScoringError(f"{_name(self.info, pid)} is not in the batting XI.")
        st = self.batters.get(pid)
        if st is None:
            self.batters[pid] = BatterStat(pid)
        elif st.out:
            raise ScoringError(f"{_name(self.info, pid)} is already out.")
        else:  # a retired-hurt batter coming back
            st.at_crease, st.retired_hurt, st.dismissal, st.wicket_type = True, False, "", None
        if slot == "striker":
            self.striker = pid
        else:
            self.non_striker = pid
        self.pending = None
        self._maybe_start_partnership()

    def _remaining(self) -> list:
        at = {self.striker, self.non_striker}
        return [p for p in self.info.batting_xi if p not in at and not (p in self.batters and self.batters[p].out)]

    def _recompute_pending(self) -> None:
        if self.striker is None:
            self.pending = "striker"
        elif self.non_striker is None and not self.alone:
            self.pending = "non_striker"
        else:
            self.pending = None

    def _after_removal(self) -> None:
        """A batter has left the crease: wait for a replacement, or let the last man bat alone."""
        if self.striker is not None and self.non_striker is not None:
            return
        at = [p for p in (self.striker, self.non_striker) if p is not None]
        if self._remaining():
            self._recompute_pending()
        elif self.rules.last_man_batting_allowed and len(at) == 1 and self.wickets < self.max_wkts:
            self.striker, self.non_striker, self.alone, self.pending = at[0], None, True, None
            self._maybe_start_partnership()
        else:
            self._recompute_pending()

    def _wicket(self, out_id, wt: str, b: BallEvent, bowler: BowlerStat | None) -> None:
        st = self.batters.get(out_id)
        if st is None:  # timed out before reaching the crease
            st = self.batters[out_id] = BatterStat(out_id)
        st.at_crease = False
        st.wicket_type, st.fielder_id = wt, b.fielder_id
        st.bowler_id = b.bowler_id if wt in BOWLER_CREDIT else None
        st.dismissal = _dismissal_text(self.info, wt, st.bowler_id, b.fielder_id)
        if wt == "retired_hurt":
            st.retired_hurt = True
            self._close_partnership("retired_hurt")
            return
        st.out = True
        self.wickets += 1
        self.fow.append(FallOfWicket(self.wickets, self.runs, out_id, overs_text(self.legal), wt))
        if wt in BOWLER_CREDIT and bowler is not None:
            bowler.wickets += 1
        if self.over_open and self.over_summaries:
            self.over_summaries[-1].wickets += 1
        self._close_partnership("wicket" if wt != "retired_out" else "retired_out")

    def _check_end(self) -> None:
        if self.finished:
            return
        if self.info.target is not None and self.runs >= self.info.target:
            self.finished, self.end_reason = True, "target"
        elif self.wickets >= self.max_wkts:
            self.finished, self.end_reason = True, "all_out"
        elif self.legal >= self.total_overs * 6:
            self.finished, self.end_reason = True, "overs"

    # ---- events
    def apply(self, b: BallEvent) -> None:
        if self.finished:
            raise ScoringError("A ball was recorded after the innings had ended.")
        self.deliveries += 1
        if b.extra_type == "penalty" and b.extra_runs == 0:
            self._change(b)
        elif b.extra_type == "penalty":
            self.runs += b.extra_runs
            self.extras.penalty += b.extra_runs
        elif b.wicket_type in DEAD_WICKETS:
            self._dead_wicket(b)
        else:
            self._delivery(b)
        self._check_end()

    def _change(self, b: BallEvent) -> None:
        """A 0-run 'penalty' entry is a correction: a replacement bowler mid-over, or the batters swapping ends."""
        if self.over_open and b.bowler_id != self.bowler:
            self.bowler, self.over_split = b.bowler_id, True
            self._bowler(b.bowler_id).overs_started += 1
            self.over_summaries[-1].extra_bowler_ids.append(b.bowler_id)
        elif None not in (self.striker, self.non_striker) and (b.striker_id, b.non_striker_id) == (
                self.non_striker, self.striker):
            self.striker, self.non_striker = self.non_striker, self.striker
        else:
            raise ScoringError("Unrecognised change entry.")
        

    def _dead_wicket(self, b: BallEvent) -> None:
        wt, out_id = b.wicket_type, b.player_out_id
        if wt == "timed_out":
            if self.pending is None:
                raise ScoringError("A time out needs a batter who has not yet reached the crease.")
            self._wicket(out_id, wt, b, None)
            self._after_removal()
            return
        if self.pending is not None or out_id not in (self.striker, self.non_striker):
            raise ScoringError("A retirement must be of a batter who is at the crease.")
        self._wicket(out_id, wt, b, None)
        if self.striker == out_id:
            self.striker = None
        else:
            self.non_striker = None
        self._after_removal()

    def _delivery(self, b: BallEvent) -> None:
        rules, et, wt = self.rules, b.extra_type, b.wicket_type
        # who is at the crease (a new batter may be filling an empty place)
        if self.pending == "striker":
            if b.non_striker_id != self.non_striker:
                raise ScoringError("Ball does not match the batters at the crease.")
            self._arrive(b.striker_id, "striker")
        elif self.pending == "non_striker":
            if b.striker_id != self.striker:
                raise ScoringError("Ball does not match the batters at the crease.")
            self._arrive(b.non_striker_id, "non_striker")
        elif (b.striker_id, b.non_striker_id) != (self.striker, self.non_striker):
            raise ScoringError("Ball does not match the batters at the crease.")
        # the over and the bowler
        if not self.over_open:
            self.over_open, self.over_legal, self.over_charged, self.bowler = True, 0, 0, b.bowler_id
            self._bowler(b.bowler_id).overs_started += 1
            self.over_summaries.append(OverSummary(len(self.over_summaries) + 1, b.bowler_id))
        elif b.bowler_id != self.bowler:
            raise ScoringError("The bowler cannot change in the middle of an over.")
        bowler, bat = self._bowler(self.bowler), self.batters[self.striker]
        over = self.over_summaries[-1]

        # runs, extras and who is charged
        charged, run_run = b.runs_off_bat, b.runs_off_bat
        if et == "wide":
            self.extras.wides += b.extra_runs
            charged += b.extra_runs
            run_run = b.extra_runs - rules.wide_runs
            bowler.wides += 1
        elif et == "noball":
            self.extras.noballs += rules.noball_runs
            excess = max(b.extra_runs - rules.noball_runs, 0)
            self.extras.byes += excess
            charged += rules.noball_runs
            run_run += excess
            bowler.noballs += 1
        elif et == "bye":
            self.extras.byes += b.extra_runs
            run_run = b.extra_runs
        elif et == "legbye":
            self.extras.leg_byes += b.extra_runs
            run_run = b.extra_runs
        total = b.runs_off_bat + b.extra_runs
        self.runs += total
        if et != "wide":
            bat.balls += 1
        bat.runs += b.runs_off_bat
        if et in ("none", "noball"):
            bat.fours += b.runs_off_bat == 4
            bat.sixes += b.runs_off_bat == 6
        bowler.runs += charged
        self.over_charged += charged
        over.runs += total
        over.labels.append(b.label)
        part = self.part
        if part is not None:
            part.runs += total
            part.extras += b.extra_runs
            part.balls += 1 if b.legal_ball_flag else 0
            part.batter_runs[self.striker] = part.batter_runs.get(self.striker, 0) + b.runs_off_bat
        if b.legal_ball_flag:
            self.legal += 1
            self.over_legal += 1
            bowler.balls += 1
        # wicket
        out_id = None
        if wt is not None:
            out_id = b.player_out_id if b.player_out_id is not None else self.striker
            self._wicket(out_id, wt, b, bowler)
        # free hit: starts after a no-ball, survives wides and further no-balls
        if et == "noball":
            self.free_hit = rules.free_hit_on_noball
        elif et != "wide":
            self.free_hit = False
        # strike: odd runs swap, a wicket leaves an empty place, the end of an over swaps again
        s, n = self.striker, self.non_striker
        if not self.alone and run_run % 2 == 1:
            s, n = n, s
        if out_id is not None:
            s = None if s == out_id else s
            n = None if n == out_id else n
        self.striker, self.non_striker = s, n
        if out_id is not None:
            self._after_removal()
        if b.legal_ball_flag and self.over_legal == 6:
            self.over_open, self.last_over_bowler = False, self.bowler
            over.complete = True
            if self.over_charged == 0 and not self.over_split:
                bowler.maidens += 1
                over.maiden = True
            if not self.alone:
                self.striker, self.non_striker = self.non_striker, self.striker
            if not self.finished:
                self._recompute_pending()

    # ---- result
    def state(self, balls: tuple) -> InningsState:
        info = self.info
        balls_left = max(self.total_overs * 6 - self.legal, 0)
        required = rate = None
        if info.target is not None:
            required = max(info.target - self.runs, 0)
            rate = 0.0 if required == 0 else (round(required * 6 / balls_left, 2) if balls_left else None)
        return InningsState(
            info=info, rules=self.rules, balls=balls, runs=self.runs, wickets=self.wickets,
            legal_balls=self.legal, overs=overs_text(self.legal),
            run_rate=round(self.runs * 6 / self.legal, 2) if self.legal else None, extras=self.extras,
            striker_id=self.striker, non_striker_id=self.non_striker,
            needs_new_batter=self.pending is not None and not self.finished,
            bowler_id=self.bowler if self.over_open else None, last_over_bowler_id=self.last_over_bowler,
            needs_bowler=not self.over_open and not self.finished, balls_in_over=self.over_legal if self.over_open else 0,
            over_complete=self.legal > 0 and not self.over_open and self.legal % 6 == 0,
            free_hit_next=self.free_hit, batters=self.batters, bowlers=self.bowlers, partnerships=self.closed,
            current_partnership=self.part, fall_of_wickets=self.fow, over_summaries=self.over_summaries,
            retired_hurt_ids=[p for p, s in self.batters.items() if s.retired_hurt],
            finished=self.finished, end_reason=self.end_reason, target=info.target, required_runs=required,
            required_rate=rate, balls_left=balls_left, total_overs=self.total_overs)


def compute_state(info: InningsInfo, rules: Rules, balls) -> InningsState:
    """Rebuild the whole scorecard from stored balls. Deleted balls are ignored; order is by seq_no."""
    active = tuple(sorted((b for b in balls if not b.is_deleted), key=lambda b: b.seq_no))
    replay = _Replay(info, rules)
    for b in active:
        replay.apply(b)
    return replay.state(active)

def _validate_change(state: InningsState, d: Delivery) -> list[str]:
    """Checks for 'swap batters' and 'replace bowler' entries."""
    info, rules, errs = state.info, state.rules, []
    if d.swap_batters and d.replace_bowler_id is not None:
        return ["Make one change at a time."]
    if (d.runs_off_bat or d.extra_runs or d.wicket_type or d.new_batter_id or d.player_out_id
            or d.extra_type != "none"):
        return ["A change cannot carry runs, a wicket or a new batter."]
    if state.needs_new_batter:
        return ["Choose the new batter first."]
    if d.swap_batters:
        if state.striker_id is None or state.non_striker_id is None:
            errs.append("There are not two batters at the crease to swap.")
        return errs
    bid = d.replace_bowler_id
    if state.bowler_id is None:
        errs.append("A bowler can only be replaced in the middle of an over.")
    elif bid == state.bowler_id:
        errs.append("That bowler is already bowling this over.")
    elif info.bowling_xi and bid not in info.bowling_xi:
        errs.append(f"{_name(info, bid)} is not in the bowling XI.")
    elif bid == state.last_over_bowler_id:
        errs.append(f"{_name(info, bid)} bowled the last over and cannot bowl two in a row.")
    elif rules.max_overs_per_bowler is not None and (
            bid in state.bowlers and state.bowlers[bid].overs_started >= rules.max_overs_per_bowler):
        errs.append(f"{_name(info, bid)} has already bowled the maximum {rules.max_overs_per_bowler} over(s).")
    return errs

# ===================================================================== validation + scoring
def validate_delivery(state: InningsState, d: Delivery) -> list[str]:
    """Returns the reasons a proposed ball is not allowed (empty list = fine)."""
    if state.finished:
        return ["The innings is over."]
    rules, info, errs = state.rules, state.info, []
    et, wt = d.extra_type, d.wicket_type
    if d.swap_batters or d.replace_bowler_id is not None:
        if d.swap_batters and d.replace_bowler_id is not None:
            errs.append("Swap batters and replace bowler are one change at a time.")
        if d.runs_off_bat or d.extra_type != "none" or d.extra_runs or d.wicket_type is not None or d.player_out_id is not None or d.fielder_id is not None:
            errs.append("A mid-innings change cannot carry runs, extras, or a wicket.")
        if d.new_batter_id is not None:
            errs.append("A mid-innings change cannot carry a new batter.")
        if d.swap_batters:
            if state.needs_new_batter:
                errs.append("Choose the new batter first.")
            elif state.striker_id is None or state.non_striker_id is None:
                errs.append("There are not two batters at the crease to swap ends.")
            elif state.bowler_id is None and state.last_over_bowler_id is None and info.opening_bowler_id is None:
                errs.append("No bowler yet: score a ball before swapping the batters.")
        else:
            bid = d.replace_bowler_id
            if state.bowler_id is None:
                errs.append("A bowler can only be replaced in the middle of an over.")
            elif bid is None:
                errs.append("Choose the replacement bowler.")
            else:
                if bid == state.bowler_id:
                    errs.append("The replacement bowler is already bowling.")
                if info.bowling_xi and bid not in info.bowling_xi:
                    errs.append("The replacement bowler is not in the bowling XI.")
                if bid == state.last_over_bowler_id:
                    errs.append("The replacement bowler bowled two in a row.")
                if rules.max_overs_per_bowler is not None:
                    bowler = state.bowlers.get(bid)
                    if bowler is not None and bowler.overs_started >= rules.max_overs_per_bowler:
                        errs.append("The replacement bowler has already bowled the maximum "
                                    f"{rules.max_overs_per_bowler} over(s).")
        return errs
    if et not in EXTRA_TYPES:
        return [f"Unknown extra type '{et}'."]
    if wt is not None and wt not in WICKET_TYPES:
        return [f"Unknown wicket type '{wt}'."]
    if d.runs_off_bat < 0 or d.extra_runs < 0:
        return ["Runs cannot be negative."]

    dead = et == "penalty" or wt in DEAD_WICKETS
    # --- shape of the ball
    if et == "none" and d.extra_runs:
        errs.append("extra_runs needs an extra type (wide, noball, bye, legbye).")
    if et == "wide":
        if d.runs_off_bat:
            errs.append("A batter cannot score off a wide; put the runs in extra_runs.")
        if d.extra_runs < rules.wide_runs:
            errs.append(f"A wide is at least {rules.wide_runs} run(s) (the penalty).")
    if et == "noball" and d.extra_runs < rules.noball_runs:
        errs.append(f"A no-ball is at least {rules.noball_runs} run(s) (the penalty).")
    if et in ("bye", "legbye"):
        if d.runs_off_bat:
            errs.append("Byes and leg byes are not scored off the bat.")
        if d.extra_runs < 1:
            errs.append("Enter the number of byes/leg byes run.")
    if et == "penalty":
        if d.runs_off_bat or d.extra_runs < 1 or wt is not None:
            errs.append("Penalty runs are just a number of extra runs, with no bat runs or wicket.")
    # --- who is at the crease
    s, n = state.striker_id, state.non_striker_id
    if dead:
        if d.new_batter_id is not None:
            errs.append("A new batter cannot arrive on this entry; score the next ball with new_batter_id.")
        if state.needs_new_batter and wt != "timed_out":
            errs.append("Choose the new batter first (with the next ball) before recording this.")
    elif state.needs_new_batter:
        if d.new_batter_id is None:
            errs.append("Choose the new batter first.")
        else:
            nb = d.new_batter_id
            st = state.batters.get(nb)
            if info.batting_xi and nb not in info.batting_xi:
                errs.append("The new batter is not in the batting XI.")
            elif st is not None and st.out:
                errs.append(f"{_name(info, nb)} is already out.")
            elif nb in (s, n):
                errs.append(f"{_name(info, nb)} is already at the crease.")
            elif s is None:
                s = nb
            else:
                n = nb
    elif d.new_batter_id is not None:
        errs.append("There is no empty place at the crease for a new batter.")
    if errs:
        return errs
    # --- the bowler
    if not dead:
        if state.bowler_id is not None:
            if d.bowler_id not in (None, state.bowler_id):
                errs.append("The bowler cannot change in the middle of an over.")
        else:
            bid = d.bowler_id if d.bowler_id is not None else (
                info.opening_bowler_id if not state.bowlers else None)
            if bid is None:
                errs.append("Choose the bowler for this over.")
            elif info.bowling_xi and bid not in info.bowling_xi:
                errs.append(f"{_name(info, bid)} is not in the bowling XI.")
            elif bid == state.last_over_bowler_id:
                errs.append(f"{_name(info, bid)} bowled the last over and cannot bowl two in a row.")
            elif rules.max_overs_per_bowler is not None and (
                    bid in state.bowlers and state.bowlers[bid].overs_started >= rules.max_overs_per_bowler):
                errs.append(f"{_name(info, bid)} has already bowled the maximum "
                            f"{rules.max_overs_per_bowler} over(s).")
    if wt is None:
        return errs
    # --- dismissals
    out = d.player_out_id
    if wt in DEAD_WICKETS:
        if et != "none" or d.runs_off_bat or d.extra_runs:
            errs.append("A retirement or time out carries no runs.")
        if wt == "timed_out":
            if not state.needs_new_batter:
                errs.append("A time out needs a batter who has not yet reached the crease.")
            elif out is None or out in (s, n) or (out in state.batters and state.batters[out].out) or (
                    info.batting_xi and out not in info.batting_xi):
                errs.append("Choose the incoming batter who timed out.")
        elif state.needs_new_batter:
            errs.append("Choose the new batter before recording a retirement.")
        elif out not in (state.striker_id, state.non_striker_id) or out is None:
            errs.append("The retiring batter must be at the crease.")
        return errs
    if et not in _ALLOWED_ON[wt]:
        errs.append(f"A batter cannot be out {wt.replace('_', ' ')} off a "
                    f"{'no-ball' if et == 'noball' else et if et != 'none' else 'normal ball'}.")
    if state.free_hit_next and wt in _FREE_HIT_BLOCKED:
        errs.append("Only a run out is possible on a free hit.")
    if wt in BOWLER_CREDIT:
        if d.runs_off_bat:
            errs.append(f"No runs are scored when a batter is out {wt.replace('_', ' ')}.")
        if out not in (None, s):
            errs.append("Only the batter on strike can be out that way.")
        out = s
    elif out is None or out not in (s, n):
        errs.append("Choose which batter at the crease is out.")
    elif out in state.batters and state.batters[out].out:
        errs.append(f"{_name(info, out)} is already out.")
    return errs

def _apply_change(state: InningsState, d: Delivery, seq: int):
    s, n = state.striker_id, state.non_striker_id
    if d.swap_batters:
        s, n = n, s
        bowler = state.bowler_id if state.bowler_id is not None else (
            state.last_over_bowler_id if state.last_over_bowler_id is not None else state.info.opening_bowler_id)
        if bowler is None:
            raise ScoringError("No bowler yet: score a ball before swapping the batters.")
    else:
        bowler = d.replace_bowler_id
    over_no = state.legal_balls // 6
    event = BallEvent(seq_no=seq, over_no=over_no, ball_in_over=state.legal_balls - over_no * 6, legal_ball_flag=False,
                      striker_id=s, non_striker_id=n, bowler_id=bowler, extra_type="penalty", extra_runs=0)
    return compute_state(state.info, state.rules, list(state.balls) + [event]), event

def apply_ball(state: InningsState, d: Delivery, next_seq: int | None = None):
    """Scores one ball. Returns (new_state, BallEvent). The event is what gets stored.
    next_seq: pass max(seq_no)+1 over ALL stored balls (deleted ones too) so numbers never repeat."""
    errs = validate_delivery(state, d)
    if errs:
        raise ScoringError(" ".join(errs))
    info, rules = state.info, state.rules
    seq = next_seq if next_seq is not None else (state.balls[-1].seq_no + 1 if state.balls else 1)
    if d.swap_batters or d.replace_bowler_id is not None:
        return _apply_change(state, d, seq)
    s, n = state.striker_id, state.non_striker_id
    wt, et = d.wicket_type, d.extra_type
    dead = et == "penalty" or wt in DEAD_WICKETS
    out = d.player_out_id
    if state.needs_new_batter and wt != "timed_out":
        if s is None:
            s = d.new_batter_id
        else:
            n = d.new_batter_id
    if wt == "timed_out":  # the late batter is recorded in the empty place
        if s is None:
            s = out
        else:
            n = out
    if wt in BOWLER_CREDIT:
        out = s
    if dead:
        bowler = state.bowler_id if state.bowler_id is not None else (
            state.last_over_bowler_id if state.last_over_bowler_id is not None else info.opening_bowler_id)
        bowler = d.bowler_id if d.bowler_id is not None else bowler
        if bowler is None:
            raise ScoringError("Choose a bowler for this entry.")
        legal = False
    else:
        bowler = state.bowler_id if state.bowler_id is not None else (
            d.bowler_id if d.bowler_id is not None else info.opening_bowler_id)
        legal = _legal(rules, et)
    over_no = state.legal_balls // 6
    event = BallEvent(
        seq_no=seq, over_no=over_no, ball_in_over=state.legal_balls + (1 if legal else 0) - over_no * 6,
        legal_ball_flag=legal, striker_id=s, non_striker_id=n, bowler_id=bowler, runs_off_bat=d.runs_off_bat,
        extra_type=et, extra_runs=d.extra_runs, wicket_type=wt, player_out_id=out, fielder_id=d.fielder_id,
        is_free_hit=state.free_hit_next and not dead)
    return compute_state(info, rules, list(state.balls) + [event]), event


def undo_last_ball(info: InningsInfo, rules: Rules, balls):
    """Soft-deletes the last non-deleted ball and recomputes. Returns (all_balls, state, undone_ball).
    Nothing is removed: the ball is kept with is_deleted=True, exactly like the table does."""
    ordered = sorted(balls, key=lambda b: b.seq_no)
    last = next((b for b in reversed(ordered) if not b.is_deleted), None)
    if last is None:
        return ordered, compute_state(info, rules, ordered), None
    updated = [replace(b, is_deleted=True) if b.seq_no == last.seq_no else b for b in ordered]
    return updated, compute_state(info, rules, updated), last


# ===================================================================== match result
@dataclass
class MatchResult:
    result_type: str  # 'win' | 'tie' | 'no_result' | 'super_over'
    winner_team_id: int | None
    margin_text: str
    margin_runs: int | None = None
    margin_wickets: int | None = None
    needs_super_over: bool = False


def _innings_winner(first: InningsState, second: InningsState, rules: Rules, team_names: dict | None):
    """('win'|'tie', winner_team_id, margin_text, runs_margin, wickets_margin) for two finished innings."""
    nm = team_names or {}
    t1, t2 = first.info.batting_team_id, second.info.batting_team_id
    # The runs the chasing side needed. Normally first innings + 1; a manual (DLS-free) revision overrides it.
    need = second.info.target if second.info.target is not None else first.runs + 1
    note = " (revised target)" if need != first.runs + 1 else ""
    if second.runs >= need:
        left = max_wickets(rules, second.info.is_super_over) - second.wickets
        return "win", t2, f"{nm.get(t2, t2)} won by {left} wicket{'s' if left != 1 else ''}{note}", None, left
    if second.runs < need - 1:
        diff = need - 1 - second.runs
        return "win", t1, f"{nm.get(t1, t1)} won by {diff} run{'s' if diff != 1 else ''}{note}", diff, None
    return "tie", None, "Match tied", None, None


def match_result(rules: Rules, first: InningsState, second: InningsState | None, *, abandoned: bool = False,
                 super_over: tuple | None = None, team_names: dict | None = None) -> MatchResult:
    """Result of a match. `super_over` = (first_super_over_innings, second_super_over_innings) once played."""
    if abandoned or second is None or not second.finished:
        return MatchResult("no_result", None, "No result")
    kind, winner, text, mr, mw = _innings_winner(first, second, rules, team_names)
    if kind == "win":
        return MatchResult("win", winner, text, mr, mw)
    if not rules.super_over_enabled:
        return MatchResult("tie", None, text)
    if super_over is None or super_over[1] is None or not super_over[1].finished:
        return MatchResult("tie", None, text + " - super over needed", needs_super_over=True)
    kind, winner, text, mr, mw = _innings_winner(super_over[0], super_over[1], rules, team_names)
    if kind == "win":
        return MatchResult("super_over", winner, text + " (super over)", mr, mw)
    return MatchResult("tie", None, "Match tied (super over also tied)")


# ===================================================================== printing
def scorecard_text(state: InningsState, team_name: str = "", bowling_team_name: str = "") -> str:
    """A plain-text scorecard (used by the demo script and handy for debugging)."""
    info, lines = state.info, []
    head = f"{team_name or 'Innings ' + str(info.innings_no)}  {state.runs}/{state.wickets}  ({state.overs} ov)"
    if state.run_rate is not None:
        head += f"  RR {state.run_rate:.2f}"
    lines += [head, "-" * len(head)]
    for st in state.batters.values():
        mark = "*" if st.at_crease and not st.out else " "
        how = st.dismissal if (st.out or st.retired_hurt) else ("not out" if st.at_crease else "")
        sr = f"{st.strike_rate:.1f}" if st.strike_rate is not None else "-"
        lines.append(f"{mark}{_name(info, st.player_id):<12}{how:<22}{st.runs:>4}{st.balls:>5}  4s {st.fours} 6s {st.sixes}  SR {sr}")
    ex = state.extras
    lines.append(f" Extras {ex.total} (wd {ex.wides}, nb {ex.noballs}, b {ex.byes}, lb {ex.leg_byes}, pen {ex.penalty})")
    if state.fall_of_wickets:
        lines.append(" FoW: " + ", ".join(f"{f.wicket_no}-{f.runs} ({_name(info, f.batter_id)}, {f.overs})"
                                          for f in state.fall_of_wickets))
    lines.append(f" Bowling{(' (' + bowling_team_name + ')') if bowling_team_name else ''}:")
    for bs in state.bowlers.values():
        eco = f"{bs.economy:.2f}" if bs.economy is not None else "-"
        lines.append(f"  {_name(info, bs.player_id):<12}{bs.overs:>5} ov {bs.maidens} md {bs.runs:>3} r {bs.wickets} w"
                     f"  eco {eco}  wd {bs.wides} nb {bs.noballs}")
    parts = [(p, "") for p in state.partnerships] + ([(state.current_partnership, " (current)")]
                                                      if state.current_partnership else [])
    lines.append(" Partnerships: " + "; ".join(
        f"{p.wicket_no}w {'/'.join(_name(info, i) for i in p.batter_ids if i is not None)} {p.runs}({p.balls}){tag}"
        for p, tag in parts))
    if state.target is not None:
        lines.append(f" Target {state.target}: need {state.required_runs} from {state.balls_left} balls"
                     + (f" (RRR {state.required_rate:.2f})" if state.required_rate else ""))
    if state.finished:
        lines.append(f" Innings over: {state.end_reason.replace('_', ' ')}")
    return "\n".join(lines)