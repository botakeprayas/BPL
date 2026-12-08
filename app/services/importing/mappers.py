"""Turn free text from old files into the fixed values the database accepts.
Each function returns (value_or_None, warning_or_None)."""
from __future__ import annotations

from app.services.importing.base import norm


def _words(text: str) -> str:
    return norm(text).lower().replace("-", " ").replace("_", " ")


def map_batting(text) -> tuple[str | None, str | None]:
    t = _words(text)
    if not t:
        return None, None
    if t in ("rhb", "rh", "r", "right", "right hand", "right handed", "right hand bat"):
        return "right_hand", None
    if t in ("lhb", "lh", "l", "left", "left hand", "left handed", "left hand bat"):
        return "left_hand", None
    return None, f"batting hand '{norm(text)}' not recognised; left blank."


_SPIN_WORDS = ("spin", "orthodox", "chinaman", "offbreak", "off break", "legbreak", "leg break", "googly")
_PACE_WORDS = ("fast", "pace", "medium", "seam", "swing")


def map_bowling(text) -> tuple[str | None, str | None]:
    """'Right-arm medium' and 'Right-arm fast' both become right_arm_pace (the database has no
    separate 'medium' value); orthodox/chinaman become spin."""
    t = _words(text)
    if not t:
        return None, None
    if t in ("none", "does not bowl", "no", "dnb", "nil"):
        return "none", None
    arm = "right" if "right" in t else "left" if "left" in t else None
    if any(w in t for w in _PACE_WORDS):
        kind = "pace"
    elif any(w in t for w in _SPIN_WORDS) or "slow" in t:
        kind = "spin"
    else:
        kind = None
    if arm and kind:
        return f"{arm}_arm_{kind}", None
    return None, f"bowling style '{norm(text)}' not recognised; left blank."


def map_role(text) -> tuple[str | None, str | None]:
    t = _words(text)
    if not t:
        return None, None
    if t in ("batter", "batsman", "bat", "batting"):
        return "batter", None
    if t in ("bowler", "bowling"):
        return "bowler", None
    if t in ("all rounder", "allrounder", "ar", "all round"):
        return "all_rounder", None
    if t in ("wicket keeper", "wicketkeeper", "wk", "keeper"):
        return "wicket_keeper", None
    return None, f"role '{norm(text)}' not recognised; left blank."


def map_stage(text) -> tuple[str | None, str | None]:
    t = _words(text)
    if not t:
        return None, None
    if t in ("league", "group", "round robin", "pool", "super 4", "super four"):
        return "league", None
    if t in ("quarter", "quarter final", "quarterfinal", "qf"):
        return "quarter", None
    if t in ("semi", "semi final", "semifinal", "sf"):
        return "semi", None
    if t in ("final", "grand final"):
        return "final", None
    return None, f"stage '{norm(text)}' not recognised; left blank."


def map_result(text) -> tuple[str | None, str | None, str | None]:
    """Returns (result_type, margin_text, warning). Text like 'won by 5 runs' becomes
    result_type 'win' with that text kept as the margin."""
    t = _words(text)
    if not t:
        return None, None, None
    if t in ("tie", "tied"):
        return "tie", None, None
    if t in ("no result", "nr"):
        return "no_result", None, None
    if t in ("abandoned", "abandon"):
        return "abandoned", None, None
    if t in ("super over", "won by super over"):
        return "super_over", None, None
    if t in ("win", "won", "normal", "result"):
        return "win", None, None
    if "won" in t or "win" in t or "beat" in t:
        return "win", norm(text), None
    return None, None, f"result '{norm(text)}' not recognised; left blank."