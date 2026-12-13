"""Round-robin generator (pure logic, no database)."""
from collections import Counter
from itertools import combinations

import pytest

from app.services.fixtures import expected_match_count, round_robin_rounds


@pytest.mark.parametrize("n", range(2, 13))
def test_single_round_robin_has_n_times_n_minus_1_over_2_matches(n):
    ids = list(range(1, n + 1))
    rounds = round_robin_rounds(ids)
    matches = [m for r in rounds for m in r]
    assert len(matches) == n * (n - 1) // 2 == expected_match_count(n)
    assert all(a != b for a, b in matches), "a team must never play itself"
    pairs = [frozenset(m) for m in matches]
    assert len(set(pairs)) == len(pairs), "no pair may meet twice in a single round robin"
    assert set(pairs) == {frozenset(c) for c in combinations(ids, 2)}, "every pair meets exactly once"


@pytest.mark.parametrize("n", range(2, 13))
def test_no_team_plays_twice_in_the_same_round(n):
    for r in round_robin_rounds(list(range(1, n + 1))):
        teams = [t for m in r for t in m]
        assert len(teams) == len(set(teams))


@pytest.mark.parametrize("n", [3, 4, 5, 6, 7])
def test_home_and_away_doubles_the_matches_with_sides_swapped(n):
    ids = list(range(1, n + 1))
    matches = [m for r in round_robin_rounds(ids, legs=2) for m in r]
    assert len(matches) == n * (n - 1) == expected_match_count(n, legs=2)
    ordered = Counter(matches)
    for a, b in combinations(ids, 2):
        assert ordered[(a, b)] + ordered[(b, a)] == 2
        assert ordered[(a, b)] == 1 and ordered[(b, a)] == 1


def test_six_teams_gives_15_matches_over_5_rounds():
    rounds = round_robin_rounds([1, 2, 3, 4, 5, 6])
    assert len(rounds) == 5 and all(len(r) == 3 for r in rounds)
    assert sum(len(r) for r in rounds) == 15


def test_odd_number_of_teams_rests_one_team_per_round():
    rounds = round_robin_rounds([1, 2, 3, 4, 5])
    assert len(rounds) == 5 and all(len(r) == 2 for r in rounds)


def test_sides_are_balanced_for_six_teams():
    ids = list(range(1, 7))
    matches = [m for r in round_robin_rounds(ids) for m in r]
    as_a = Counter(dict.fromkeys(ids, 0))
    as_a.update(a for a, _ in matches)
    assert max(as_a.values()) - min(as_a.values()) <= 1  # nobody is always team A or always team B


def test_bad_input():
    assert round_robin_rounds([1]) == [] and round_robin_rounds([]) == []
    with pytest.raises(ValueError):
        round_robin_rounds([1, 2, 2])
    with pytest.raises(ValueError):
        round_robin_rounds([1, 2], legs=0)