"""Which match status changes are legal. Pure Python (no database)."""
from app.services.errors import ValidationError

ALLOWED_TRANSITIONS = {
    "scheduled": {"toss", "abandoned"},
    "toss": {"live", "abandoned"},
    "live": {"innings_break", "completed", "abandoned"},
    "innings_break": {"live", "completed", "abandoned"},
    "completed": set(),
    "abandoned": {"scheduled"},  # reinstate
}

LABELS = {
    "scheduled": "scheduled", "toss": "toss done", "live": "live",
    "innings_break": "innings break", "completed": "completed", "abandoned": "cancelled",
}


def can_transition(old: str, new: str) -> bool:
    return new in ALLOWED_TRANSITIONS.get(old, set())


def ensure_transition(old: str, new: str) -> None:
    """Raises ValidationError for an illegal change such as scheduled -> live or completed -> toss."""
    if not can_transition(old, new):
        raise ValidationError(
            f"A {LABELS.get(old, old)} match cannot change to {LABELS.get(new, new)}."
        )