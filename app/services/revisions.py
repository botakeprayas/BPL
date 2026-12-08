"""Rules for the manual (DLS-free) changes an admin can make: reduced overs, a revised target, and ending a
match without a result. Pure Python: no database."""
from __future__ import annotations

from app.services.errors import ValidationError

NO_RESULT_KINDS = {"no_result": "No result", "abandoned": "Abandoned"}


def clean_reason(reason: str | None) -> str:
    reason = " ".join((reason or "").split())
    if len(reason) < 3:
        raise ValidationError("Give a reason (for example 'rain'): it is saved in the audit log.")
    if len(reason) > 200:
        raise ValidationError("Keep the reason under 200 characters.")
    return reason


def clean_revision(*, overs_limit: int | None, target: int | None, reason: str | None, chasing: bool, max_overs: int,
                   balls_bowled: int = 0) -> tuple[int | None, int | None, str]:
    """Checks a request to shorten an innings and/or set the chasing side's target by hand.
    Returns (overs_limit, target, reason) ready to store."""
    reason = clean_reason(reason)
    if overs_limit is None and target is None:
        raise ValidationError("Enter the new number of overs, the new target, or both.")
    if overs_limit is not None:
        if not 1 <= overs_limit <= max_overs:
            raise ValidationError(f"Overs must be between 1 and {max_overs}.")
        if overs_limit * 6 < balls_bowled:
            raise ValidationError("That innings has already gone past that many overs.")
    if target is not None:
        if not chasing:
            raise ValidationError("Only the chasing innings has a target.")
        if target < 1:
            raise ValidationError("The target must be at least 1 run.")
    return overs_limit, target, reason