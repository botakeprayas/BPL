"""Round-robin scheduling. Pure Python (no database, no web): easy to test."""
from __future__ import annotations


def expected_match_count(n_teams: int, legs: int = 1) -> int:
    """n*(n-1)/2 matches for one leg."""
    return legs * n_teams * (n_teams - 1) // 2


def round_robin_rounds(team_ids: list[int], legs: int = 1) -> list[list[tuple[int, int]]]:
    """Circle method. Returns a list of rounds; each round is a list of (team_a, team_b).
    * every pair of teams meets exactly once per leg;
    * in a round no team plays twice (with an odd number of teams one team rests each round);
    * a team never plays itself.
    legs=2 repeats all rounds with the sides swapped (home-and-away)."""
    ids = list(team_ids)
    if len(set(ids)) != len(ids):
        raise ValueError("A team appears more than once.")
    if legs < 1:
        raise ValueError("legs must be at least 1.")
    if len(ids) < 2:
        return []
    slots: list[int | None] = ids[:] + ([None] if len(ids) % 2 else [])
    n = len(slots)
    fixed, rest = slots[0], slots[1:]
    first_leg: list[list[tuple[int, int]]] = []
    for r in range(n - 1):
        arr = [fixed] + rest
        pairs = []
        for i in range(n // 2):
            a, b = arr[i], arr[n - 1 - i]
            if a is None or b is None:
                continue  # the "bye"
            pairs.append((a, b))
        first_leg.append(pairs)
        rest = rest[-1:] + rest[:-1]
    # Give "team A" (batting/home side label) to whichever team has had it less often so far,
    # so no team is always team A or always team B.
    as_a: dict[int, int] = dict.fromkeys(ids, 0)
    for pairs in first_leg:
        for i, (a, b) in enumerate(pairs):
            if as_a[b] < as_a[a]:
                a, b = b, a
            pairs[i] = (a, b)
            as_a[a] += 1
    rounds: list[list[tuple[int, int]]] = []
    for leg in range(legs):
        for pairs in first_leg:
            rounds.append([(b, a) if leg % 2 == 1 else (a, b) for a, b in pairs])
    return rounds