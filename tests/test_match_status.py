"""Legal and illegal match status changes (pure logic)."""
import pytest

from app.services.errors import ValidationError
from app.services.match_status import ALLOWED_TRANSITIONS, can_transition, ensure_transition


def test_the_normal_start_flow_is_allowed():
    ensure_transition("scheduled", "toss")
    ensure_transition("toss", "live")
    ensure_transition("live", "innings_break")
    ensure_transition("innings_break", "live")
    ensure_transition("live", "completed")


@pytest.mark.parametrize("old,new", [
    ("scheduled", "live"),        # cannot skip the toss
    ("scheduled", "completed"),
    ("toss", "scheduled"),
    ("toss", "completed"),
    ("live", "toss"),
    ("live", "scheduled"),
    ("completed", "live"),        # finished matches never reopen
    ("completed", "toss"),
    ("completed", "abandoned"),
    ("abandoned", "live"),
    ("scheduled", "scheduled"),
])
def test_illegal_transitions_are_rejected(old, new):
    assert not can_transition(old, new)
    with pytest.raises(ValidationError, match="cannot change"):
        ensure_transition(old, new)


def test_unknown_status_is_rejected_and_every_status_is_listed():
    assert not can_transition("nonsense", "live")
    for targets in ALLOWED_TRANSITIONS.values():
        assert targets <= set(ALLOWED_TRANSITIONS)