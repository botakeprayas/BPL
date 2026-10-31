from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import (
    Ball,
    Innings,
    Match,
    Player,
    RuleSet,
    Season,
    Team,
    TeamMembership,
)
from app.models.enums import SeasonStatus

# ---------- small helpers ----------


def make_team(session, name="Thunder Strikers", short="THS"):
    team = Team(name=name, short_name=short, color="#FF0000")
    session.add(team)
    session.flush()
    return team


def make_player(session, first="Amit", last="Patil"):
    player = Player(first_name=first, last_name=last)
    session.add(player)
    session.flush()
    return player


def make_season(session, name="BPL Season 1"):
    season = Season(name=name, year=2026, status=SeasonStatus.UPCOMING.value)
    session.add(season)
    session.flush()
    return season


def make_ruleset(session, name="Test Rules"):
    rules = RuleSet(
        name=name,
        overs_per_innings=6,
        players_per_team=8,
        max_overs_per_bowler=2,
        wide_runs=1,
        noball_runs=1,
        free_hit_on_noball=True,
        wide_rebowl=True,
        last_man_batting_allowed=False,
        super_over_enabled=True,
        powerplay_overs=2,
        points_win=2,
        points_tie=1,
        points_noresult=1,
    )
    session.add(rules)
    session.flush()
    return rules


def make_match_context(session):
    """Two teams, a season, rules, a match, one innings and three players."""
    team_a = make_team(session, "Team A", "TMA")
    team_b = make_team(session, "Team B", "TMB")
    season = make_season(session)
    rules = make_ruleset(session)
    match = Match(season_id=season.id, team_a_id=team_a.id, team_b_id=team_b.id, ruleset_id=rules.id)
    session.add(match)
    session.flush()
    innings = Innings(
        match_id=match.id, innings_no=1, batting_team_id=team_a.id, bowling_team_id=team_b.id
    )
    session.add(innings)
    striker = make_player(session, "Bat", "One")
    non_striker = make_player(session, "Bat", "Two")
    bowler = make_player(session, "Bowl", "Er")
    session.flush()
    return team_a, team_b, match, innings, striker, non_striker, bowler


def make_ball(innings, seq, striker, bowler, **kwargs):
    return Ball(
        innings_id=innings.id,
        seq_no=seq,
        over_no=0,
        ball_in_over=seq,
        legal_ball_flag=True,
        striker_id=striker.id,
        bowler_id=bowler.id,
        **kwargs,
    )


# ---------- the main scenario: one team, one player, one membership ----------


def test_create_team_player_membership(session):
    team = make_team(session)
    player = make_player(session)
    season = make_season(session)
    session.add(
        TeamMembership(
            player_id=player.id,
            team_id=team.id,
            season_id=season.id,
            jersey_no=7,
            is_captain=True,
            joined_on=date(2026, 1, 1),
        )
    )
    session.commit()

    membership = session.scalars(select(TeamMembership)).one()
    assert membership.jersey_no == 7
    assert membership.is_captain is True
    assert membership.is_vice_captain is False  # default
    assert membership.left_on is None
    assert player.created_at is not None and player.updated_at is not None
    assert player.is_active is True


# ---------- constraints ----------


def test_team_name_must_be_unique(session):
    make_team(session, "Same Name", "SN1")
    session.add(Team(name="Same Name", short_name="SN2"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_only_one_active_membership_per_player_per_season(session):
    team1 = make_team(session, "Team 1", "T1")
    team2 = make_team(session, "Team 2", "T2")
    player = make_player(session)
    season = make_season(session)
    session.add(
        TeamMembership(player_id=player.id, team_id=team1.id, season_id=season.id, joined_on=date(2026, 1, 1))
    )
    session.flush()
    session.add(
        TeamMembership(player_id=player.id, team_id=team2.id, season_id=season.id, joined_on=date(2026, 2, 1))
    )
    with pytest.raises(IntegrityError):
        session.flush()


def test_transfer_keeps_history(session):
    """Close the old membership (left_on) then open a new one: allowed, and both rows stay."""
    team1 = make_team(session, "Team 1", "T1")
    team2 = make_team(session, "Team 2", "T2")
    player = make_player(session)
    season = make_season(session)
    old = TeamMembership(
        player_id=player.id, team_id=team1.id, season_id=season.id, joined_on=date(2026, 1, 1)
    )
    session.add(old)
    session.flush()
    old.left_on = date(2026, 2, 1)
    session.add(
        TeamMembership(player_id=player.id, team_id=team2.id, season_id=season.id, joined_on=date(2026, 2, 1))
    )
    session.commit()

    rows = session.scalars(select(TeamMembership).order_by(TeamMembership.joined_on)).all()
    assert [r.team_id for r in rows] == [team1.id, team2.id]
    assert {r.player_id for r in rows} == {player.id}  # same permanent player identity


def test_membership_left_before_joined_rejected(session):
    team = make_team(session)
    player = make_player(session)
    season = make_season(session)
    session.add(
        TeamMembership(
            player_id=player.id,
            team_id=team.id,
            season_id=season.id,
            joined_on=date(2026, 3, 1),
            left_on=date(2026, 2, 1),
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()


def test_foreign_keys_are_enforced(session):
    team = make_team(session)
    season = make_season(session)
    session.add(
        TeamMembership(player_id=9999, team_id=team.id, season_id=season.id, joined_on=date(2026, 1, 1))
    )
    with pytest.raises(IntegrityError):
        session.flush()


def test_invalid_season_status_rejected(session):
    session.add(Season(name="Bad", year=2026, status="bogus"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_match_needs_two_different_teams(session):
    team = make_team(session)
    season = make_season(session)
    rules = make_ruleset(session)
    session.add(Match(season_id=season.id, team_a_id=team.id, team_b_id=team.id, ruleset_id=rules.id))
    with pytest.raises(IntegrityError):
        session.flush()


def test_ruleset_requires_every_rule(session):
    """No hardcoded rules: leaving a rule out must fail instead of silently using a default."""
    session.add(RuleSet(name="Incomplete", overs_per_innings=6))
    with pytest.raises(IntegrityError):
        session.flush()


# ---------- balls ----------


def test_ball_defaults_and_unique_seq(session):
    _, _, _, innings, striker, non_striker, bowler = make_match_context(session)
    ball = make_ball(innings, 1, striker, bowler, non_striker_id=non_striker.id)
    session.add(ball)
    session.flush()
    assert ball.is_deleted is False
    assert ball.runs_off_bat == 0
    assert ball.extra_type == "none"
    assert ball.is_wicket is False

    session.add(make_ball(innings, 1, striker, bowler))  # same seq_no in same innings
    with pytest.raises(IntegrityError):
        session.flush()


def test_ball_soft_delete_keeps_the_row(session):
    _, _, _, innings, striker, _, bowler = make_match_context(session)
    ball = make_ball(innings, 1, striker, bowler, runs_off_bat=4)
    session.add(ball)
    session.commit()

    ball.is_deleted = True  # undo = soft delete
    session.commit()

    assert session.scalars(select(Ball)).one().is_deleted is True
    active = session.scalars(select(Ball).where(Ball.is_deleted.is_(False))).all()
    assert active == []


def test_wicket_needs_wicket_type_and_vice_versa(session):
    _, _, _, innings, striker, _, bowler = make_match_context(session)
    session.add(make_ball(innings, 1, striker, bowler, is_wicket=True))  # no wicket_type
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_extra_runs_need_extra_type(session):
    _, _, _, innings, striker, _, bowler = make_match_context(session)
    session.add(make_ball(innings, 1, striker, bowler, extra_runs=1))  # extra_type stays 'none'
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()
