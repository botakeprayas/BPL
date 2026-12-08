"""Match start flow: playing XI, toss (creates innings 1), openers, status changes."""
import pytest
from sqlalchemy import select

from app import services
from app.models import AuditLog, Innings, Match, MatchPlayer, Player
from app.services import DuplicateWarning, ValidationError, match_service, start_service
from app.services import ruleset_service as rules


@pytest.fixture()
def db(session):
    return session


def world(db, preset="box_6_5", squad=7):
    """Season, two teams with `squad` players each, a rule set and one scheduled match."""
    season = services.create_season(db, "BPL 2027", 2027)
    ta, tb = services.create_team(db, "Alpha"), services.create_team(db, "Bravo")
    rs = rules.create_ruleset(db, rules.PRESETS[preset]["values"])
    squads = {}
    for team, tag in ((ta, "A"), (tb, "B")):
        squads[team.id] = []
        for i in range(1, squad + 1):
            p = services.create_player(db, {"first_name": f"{tag}Player{i}", "last_name": "X"})
            services.assign_player(db, p.id, team.id, season.id, jersey_no=i)
            squads[team.id].append(p.id)
    m = match_service.create_match(db, {"season_id": season.id, "team_a_id": ta.id, "team_b_id": tb.id, "ruleset_id": rs.id})
    return m, ta, tb, squads, rs


def xi(squads, ta, tb, n=5):
    return {ta.id: squads[ta.id][:n], tb.id: squads[tb.id][:n]}


def ready_for_toss(db, **kw):
    m, ta, tb, squads, rs = world(db, **kw)
    n = rs.players_per_team
    start_service.save_playing_xis(db, m.id, xi(squads, ta, tb, n))
    return m, ta, tb, squads, rs


# ----------------------------------------------------------- players_per_team is enforced
@pytest.mark.parametrize("n", [4, 6])
def test_xi_must_have_exactly_the_rule_set_player_count(db, n):
    m, ta, tb, squads, rs = world(db)  # 6 overs / 5 players
    with pytest.raises(ValidationError, match="exactly 5"):
        start_service.save_playing_xis(db, m.id, xi(squads, ta, tb, n))
    assert db.scalars(select(MatchPlayer)).all() == []  # nothing saved


def test_seven_a_side_rule_set_needs_seven(db):
    m, ta, tb, squads, rs = world(db, "box_8_7", squad=8)
    with pytest.raises(ValidationError, match="exactly 7"):
        start_service.save_playing_xis(db, m.id, xi(squads, ta, tb, 5))
    start_service.save_playing_xis(db, m.id, xi(squads, ta, tb, 7))
    assert start_service.xi_complete(db, m)


def test_cannot_start_match_with_fewer_players_than_the_rule(db):
    m, ta, tb, squads, rs = world(db)
    with pytest.raises(ValidationError, match="Cannot start"):
        start_service.record_toss(db, m.id, ta.id, "bat")      # nobody selected yet
    assert db.get(Match, m.id).status == "scheduled"
    # a player drops out after the toss and the XI is left short: openers are refused too
    start_service.save_playing_xis(db, m.id, xi(squads, ta, tb))
    inn = start_service.record_toss(db, m.id, ta.id, "bat")
    row = db.scalars(select(MatchPlayer).where(MatchPlayer.team_id == tb.id, MatchPlayer.batting_order == 5)).one()
    row.is_playing = False
    db.commit()
    with pytest.raises(ValidationError, match="Cannot start"):
        start_service.start_play(db, m.id, squads[ta.id][0], squads[ta.id][1], squads[tb.id][0])
    assert db.get(Match, m.id).status == "toss"


def test_xi_is_saved_in_order_and_audit_logged(db):
    m, ta, tb, squads, rs = world(db)
    start_service.save_playing_xis(db, m.id, xi(squads, ta, tb))
    rows = db.scalars(select(MatchPlayer).where(MatchPlayer.team_id == ta.id, MatchPlayer.is_playing.is_(True))
                      .order_by(MatchPlayer.batting_order)).all()
    assert [r.player_id for r in rows] == squads[ta.id][:5] and [r.batting_order for r in rows] == [1, 2, 3, 4, 5]
    assert all(not r.is_substitute for r in rows)
    assert db.scalars(select(AuditLog).where(AuditLog.entity == "match", AuditLog.action == "playing_xi")).one()


def test_xi_validation_rules(db):
    m, ta, tb, squads, rs = world(db)
    sel = xi(squads, ta, tb)
    # a player from the other team (or outside the list) cannot be picked
    with pytest.raises(ValidationError, match="not in this team's list"):
        start_service.save_playing_xis(db, m.id, {ta.id: squads[ta.id][:4] + [squads[tb.id][0]], tb.id: sel[tb.id]})
    # the same name ticked twice counts once
    with pytest.raises(ValidationError, match="exactly 5"):
        start_service.save_playing_xis(db, m.id, {ta.id: squads[ta.id][:4] + [squads[ta.id][0]], tb.id: sel[tb.id]})
    assert db.scalars(select(MatchPlayer)).all() == []


# ----------------------------------------------------------------- last-minute players
def test_add_existing_player_as_last_minute_substitute_and_swap_into_xi(db):
    m, ta, tb, squads, rs = ready_for_toss(db)
    outsider = services.create_player(db, {"first_name": "Zed", "last_name": "Outsider"})
    assert outsider in start_service.add_options(db, m, ta.id)
    start_service.add_last_minute_player(db, m.id, ta.id, player_id=outsider.id)
    row = db.scalars(select(MatchPlayer).where(MatchPlayer.player_id == outsider.id)).one()
    assert (row.team_id, row.is_substitute, row.is_playing) == (ta.id, True, False)
    pool = {c.player.id: c for c in start_service.team_pool(db, m, ta.id)}
    assert pool[outsider.id].substitute and not pool[outsider.id].selected
    start_service.save_playing_xis(db, m.id, {ta.id: squads[ta.id][:4] + [outsider.id], tb.id: squads[tb.id][:5]})
    assert outsider.id in start_service.playing_ids(db, m.id, ta.id)
    assert squads[ta.id][4] not in start_service.playing_ids(db, m.id, ta.id)


def test_create_new_player_inline_and_duplicate_warning(db):
    m, ta, tb, squads, rs = ready_for_toss(db)
    p = start_service.add_last_minute_player(db, m.id, ta.id, new_player={"first_name": "Newbie", "last_name": "Kale"})
    assert db.get(Player, p.id).is_active and db.scalars(select(MatchPlayer).where(MatchPlayer.player_id == p.id)).one().is_substitute
    with pytest.raises(DuplicateWarning):
        start_service.add_last_minute_player(db, m.id, tb.id, new_player={"first_name": "Newbie", "last_name": "Kale"})
    again = start_service.add_last_minute_player(db, m.id, tb.id, new_player={"first_name": "Newbie", "last_name": "Kale"}, force=True)
    assert again.id != p.id


def test_last_minute_player_validations(db):
    m, ta, tb, squads, rs = ready_for_toss(db)
    gone = services.create_player(db, {"first_name": "Gone", "last_name": "Away"})
    services.set_player_active(db, gone.id, False)
    with pytest.raises(ValidationError, match="inactive"):
        start_service.add_last_minute_player(db, m.id, ta.id, player_id=gone.id)
    with pytest.raises(ValidationError, match="already in the Alpha squad"):
        start_service.add_last_minute_player(db, m.id, ta.id, player_id=squads[ta.id][6])
    with pytest.raises(ValidationError, match="other team's playing XI"):
        start_service.add_last_minute_player(db, m.id, tb.id, player_id=squads[ta.id][0])
    with pytest.raises(ValidationError, match="Choose a player"):
        start_service.add_last_minute_player(db, m.id, ta.id)
    with pytest.raises(ValidationError, match="not playing"):
        start_service.add_last_minute_player(db, m.id, 9999, player_id=services.create_player(db, {"first_name": "Q"}).id)


# ------------------------------------------------------------------- toss -> innings 1
@pytest.mark.parametrize("winner,decision,batting", [("a", "bat", "a"), ("a", "field", "b"), ("b", "bat", "b"), ("b", "field", "a")])
def test_toss_creates_innings_one_with_correct_batting_and_bowling_teams(db, winner, decision, batting):
    m, ta, tb, squads, rs = ready_for_toss(db)
    teams = {"a": ta.id, "b": tb.id}
    inn = start_service.record_toss(db, m.id, teams[winner], decision)
    other = {"a": "b", "b": "a"}
    db.refresh(m)
    assert (m.status, m.toss_winner_id, m.toss_decision) == ("toss", teams[winner], decision)
    assert (inn.innings_no, inn.status, inn.is_super_over) == (1, "not_started", False)
    assert inn.batting_team_id == teams[batting] and inn.bowling_team_id == teams[other[batting]]
    assert db.scalars(select(Innings).where(Innings.match_id == m.id)).one().id == inn.id


def test_correcting_the_toss_updates_innings_one_instead_of_duplicating(db):
    m, ta, tb, squads, rs = ready_for_toss(db)
    start_service.record_toss(db, m.id, ta.id, "bat")
    inn = start_service.record_toss(db, m.id, ta.id, "field")
    assert db.scalars(select(Innings).where(Innings.match_id == m.id)).one().id == inn.id
    assert (inn.batting_team_id, inn.bowling_team_id) == (tb.id, ta.id)
    assert len(db.scalars(select(AuditLog).where(AuditLog.action == "toss")).all()) == 2


def test_toss_input_checks(db):
    m, ta, tb, squads, rs = ready_for_toss(db)
    with pytest.raises(ValidationError, match="which team"):
        start_service.record_toss(db, m.id, 9999, "bat")
    with pytest.raises(ValidationError, match="bats or bowls"):
        start_service.record_toss(db, m.id, ta.id, "sing")
    assert db.scalars(select(Innings)).all() == [] and db.get(Match, m.id).status == "scheduled"


# ---------------------------------------------------------- openers -> live, transitions
def test_openers_start_the_match_and_land_on_a_live_innings(db):
    m, ta, tb, squads, rs = ready_for_toss(db)
    inn = start_service.record_toss(db, m.id, ta.id, "bat")
    striker, non_striker, bowler = squads[ta.id][0], squads[ta.id][1], squads[tb.id][0]
    start_service.start_play(db, m.id, striker, non_striker, bowler)
    db.refresh(m)
    db.refresh(inn)
    assert m.status == "live" and inn.status == "in_progress"
    assert (inn.opening_striker_id, inn.opening_non_striker_id, inn.opening_bowler_id) == (striker, non_striker, bowler)
    assert start_service.wizard_step(db, m) == "score"
    assert start_service.innings_score(db, inn.id) == {"runs": 0, "wickets": 0, "balls": 0, "overs": "0.0"}
    assert [a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity == "match").order_by(AuditLog.id))][-3:] == \
        ["playing_xi", "toss", "start"]


def test_opener_validation(db):
    m, ta, tb, squads, rs = ready_for_toss(db)
    start_service.record_toss(db, m.id, ta.id, "bat")
    a, b = squads[ta.id], squads[tb.id]
    with pytest.raises(ValidationError, match="two different"):
        start_service.start_play(db, m.id, a[0], a[0], b[0])
    with pytest.raises(ValidationError, match="batting team"):
        start_service.start_play(db, m.id, a[0], b[1], b[0])          # non-striker from the wrong team
    with pytest.raises(ValidationError, match="batting team"):
        start_service.start_play(db, m.id, a[6], a[1], b[0])          # in the squad but not in the XI
    with pytest.raises(ValidationError, match="bowling team"):
        start_service.start_play(db, m.id, a[0], a[1], a[2])          # bowler from the batting team
    assert db.get(Match, m.id).status == "toss"


def test_illegal_status_changes_are_rejected(db):
    m, ta, tb, squads, rs = ready_for_toss(db)
    a, b = squads[ta.id], squads[tb.id]
    with pytest.raises(ValidationError, match="cannot change to live"):
        start_service.start_play(db, m.id, a[0], a[1], b[0])          # scheduled -> live skips the toss
    start_service.record_toss(db, m.id, ta.id, "bat")
    start_service.start_play(db, m.id, a[0], a[1], b[0])
    for call in (
        lambda: start_service.record_toss(db, m.id, ta.id, "bat"),
        lambda: start_service.save_playing_xis(db, m.id, xi(squads, ta, tb)),
        lambda: start_service.start_play(db, m.id, a[0], a[1], b[0]),
        lambda: start_service.add_last_minute_player(db, m.id, ta.id, player_id=services.create_player(db, {"first_name": "Late"}).id),
        lambda: match_service.cancel_match(db, m.id),
        lambda: match_service.reschedule_match(db, m.id, "2027-03-01T10:00"),
    ):
        with pytest.raises(ValidationError):
            call()
    assert db.get(Match, m.id).status == "live"


def test_a_match_can_still_be_cancelled_after_the_toss(db):
    m, ta, tb, squads, rs = ready_for_toss(db)
    start_service.record_toss(db, m.id, ta.id, "bat")
    match_service.cancel_match(db, m.id, "Rain")
    assert db.get(Match, m.id).status == "abandoned"
    assert start_service.wizard_step(db, db.get(Match, m.id)) == "closed"
    with pytest.raises(ValidationError):
        start_service.record_toss(db, m.id, ta.id, "bat")


def test_wizard_step_follows_the_match_state(db):
    m, ta, tb, squads, rs = world(db)
    assert start_service.wizard_step(db, m) == "squads"
    start_service.save_playing_xis(db, m.id, xi(squads, ta, tb))
    assert start_service.wizard_step(db, m) == "toss"
    start_service.record_toss(db, m.id, tb.id, "field")
    assert start_service.wizard_step(db, m) == "openers"