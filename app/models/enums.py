"""Allowed values for status/type columns.

They are stored as plain strings and protected by CHECK constraints (portable across
SQLite and PostgreSQL). Adding a value later = edit the enum + a small migration.
"""
from enum import StrEnum


class BattingStyle(StrEnum):
    RIGHT_HAND = "right_hand"
    LEFT_HAND = "left_hand"


class BowlingStyle(StrEnum):
    NONE = "none"
    RIGHT_ARM_PACE = "right_arm_pace"
    LEFT_ARM_PACE = "left_arm_pace"
    RIGHT_ARM_SPIN = "right_arm_spin"
    LEFT_ARM_SPIN = "left_arm_spin"


class PlayerRole(StrEnum):
    BATTER = "batter"
    BOWLER = "bowler"
    ALL_ROUNDER = "all_rounder"
    WICKET_KEEPER = "wicket_keeper"


class SeasonStatus(StrEnum):
    UPCOMING = "upcoming"
    LIVE = "live"
    COMPLETED = "completed"


class MatchStage(StrEnum):
    LEAGUE = "league"
    QUARTER = "quarter"
    SEMI = "semi"
    FINAL = "final"


class MatchStatus(StrEnum):
    SCHEDULED = "scheduled"
    TOSS = "toss"
    LIVE = "live"
    INNINGS_BREAK = "innings_break"
    COMPLETED = "completed"
    ABANDONED = "abandoned"


class TossDecision(StrEnum):
    BAT = "bat"
    FIELD = "field"


class ResultType(StrEnum):
    WIN = "win"
    TIE = "tie"
    NO_RESULT = "no_result"
    ABANDONED = "abandoned"
    SUPER_OVER = "super_over"


class InningsStatus(StrEnum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


class ExtraType(StrEnum):
    NONE = "none"
    WIDE = "wide"
    NOBALL = "noball"
    BYE = "bye"
    LEGBYE = "legbye"
    PENALTY = "penalty"


class WicketType(StrEnum):
    BOWLED = "bowled"
    CAUGHT = "caught"
    LBW = "lbw"
    RUN_OUT = "run_out"
    STUMPED = "stumped"
    HIT_WICKET = "hit_wicket"
    RETIRED_OUT = "retired_out"
    OBSTRUCTING_FIELD = "obstructing_field"
    TIMED_OUT = "timed_out"
    OTHER = "other"
    RETIRED_HURT = "retired_hurt"  # not a wicket: the batter may come back
