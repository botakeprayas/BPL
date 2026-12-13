"""Import pipeline: good file, bad file, re-import (idempotency), templates, web flow.
The sample data is taken from the real BPL export (teams.csv, players.csv, matches.csv, season stats)."""
import re

import pytest
from sqlalchemy import func, select

from app import services
from app.config import get_settings
from app.models import (
    ExternalRef,
    HistoricalMatchSummary,
    HistoricalPlayerStat,
    Player,
    Season,
    Team,
    TeamMembership,
)
from app.services import importing
from app.services.importing.readers import read_table
from app.services.importing.specs import KINDS

TEAMS = "team_id,team_name\nT01,TRIDEV WORRIES\nT02,FLAME TITANS\nT03,GOLD STAR\nT04,SHREE SWAMI SAMARTH\n"
PLAYERS = (
    "player_id,player_name,team_id,team_name,batting_hand,bowling_style\n"
    "P001,Mukesh Botake,T01,TRIDEV WORRIES,,Slow left-arm orthodox\n"
    "P002,Bhushan Botake,T02,FLAME TITANS,RHB,Right-arm medium\n"
    "P003,Pratik Goul,T02,FLAME TITANS,LHB,Right-arm fast\n"
    "P004,Vaibhav,T03,GOLD STAR,,Right-arm medium\n"
    "P005,Sumit,T04,SHREE SWAMI SAMARTH,RHB,Right-arm medium\n"
    "P006,Sameer Jadyar,T03,GOLD STAR,RHB,\n"
)
MATCHES = (
    "match_id,tournament,stage,team1,team2,ground,match_datetime_raw,toss_winner,toss_decision,max_overs,"
    "team1_runs,team1_wickets,team1_balls,team2_runs,team2_wickets,team2_balls,result,winner_team,scorer,"
    "team1_captain,team2_captain\n"
    'M001,BPL 2026,Final,FLAME TITANS,GOLD STAR,"Botakewadi Home Ground, Ratnagiri",2026-03-12 23:38 UTC,'
    "GOLD STAR,field,4,38,2,24,38,4,24,Tie,,Mukesh Botake,Saurabh Botake,Dileep Botake\n"
)
BATTING = (
    "player_id,player_name,team_name,rank,matches,innings,runs,balls,highest_score,highest_not_out,not_outs,"
    "average,strike_rate,fours,sixes,fifties,hundreds\n"
    "P003,Pratik Goul,FLAME TITANS,1,8,8,123,87,36,1,2,20.5,141.38,29,0,0,0\n"
    "P001,Mukesh Botake,TRIDEV WORRIES,4,7,7,75,40,26,1,2,15.0,187.5,17,0,0,0\n"
)
BOWLING = (
    "player_id,player_name,team_name,rank,matches,innings,overs,balls_bowled,runs_conceded,wickets,"
    "best_wickets_in_innings,maidens,average,economy,strike_rate\n"
    "P001,Mukesh Botake,TRIDEV WORRIES,1,7,6,11.4,70,83,12,6,1,6.92,7.11,5.83\n"
    "P004,Vaibhav,GOLD STAR,2,7,7,9.0,54,67,10,4,0,6.7,7.44,5.4\n"
)
SEASON = "BPL 2026"


@pytest.fixture()
def db(session):
    return session


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def do(db, kind, text, commit=True, season=SEASON, filename="x.csv"):
    data = text.encode() if isinstance(text, str) else text
    fn = importing.commit_plan if commit else importing.build_plan
    return fn(db, kind, filename, data, season)


def load_all(db):
    do(db, "teams", TEAMS)
    do(db, "players", PLAYERS)
    do(db, "memberships", PLAYERS)
    do(db, "match_summaries", MATCHES)
    do(db, "player_stats", BATTING)
    do(db, "player_stats", BOWLING)


# ------------------------------------------------------------------ good file
def test_good_files_fill_the_database(db):
    plan = do(db, "teams", TEAMS, commit=False)
    assert plan.counts["create"] == 4 and count(db, Team) == 0  # dry run saves nothing
    do(db, "teams", TEAMS)
    assert count(db, Team) == 4 and count(db, ExternalRef) == 4

    do(db, "players", PLAYERS)
    assert count(db, Player) == 6
    mukesh = db.scalars(select(Player).where(Player.first_name == "Mukesh")).one()
    assert (mukesh.last_name, mukesh.bowling_style) == ("Botake", "left_arm_spin")
    bhushan = db.scalars(select(Player).where(Player.first_name == "Bhushan")).one()
    assert (bhushan.batting_style, bhushan.bowling_style) == ("right_hand", "right_arm_pace")  # medium -> pace
    assert db.scalars(select(Player).where(Player.first_name == "Vaibhav")).one().last_name == ""

    plan = do(db, "memberships", PLAYERS)
    assert plan.counts["create"] == 6 and not plan.file_error
    assert any("will be created" in n for n in plan.notes)
    assert db.scalars(select(Season)).one().year == 2026
    teams_of = services.current_teams(db, [p.id for p in db.scalars(select(Player))])
    assert sorted(v[0] for v in teams_of.values()).count("GOLD STAR · BPL 2026") == 2

    do(db, "match_summaries", MATCHES)
    m = db.scalars(select(HistoricalMatchSummary)).one()
    assert (str(m.match_date), m.stage, m.result_type, m.winner_id) == ("2026-03-12", "final", "tie", None)
    assert (m.team_a_runs, m.team_a_wickets, m.team_a_balls, m.team_b_balls) == (38, 2, 24, 24)
    assert m.external_id == "M001" and "Ratnagiri" in m.venue

    do(db, "player_stats", BATTING)
    do(db, "player_stats", BOWLING)  # merged into the same rows
    s = db.scalars(select(HistoricalPlayerStat).where(
        HistoricalPlayerStat.player_id == mukesh.id)).one()
    assert (s.matches, s.batting_innings, s.not_outs, s.runs, s.balls, s.highest_score, s.fours) == (7, 7, 2, 75, 40, 26, 17)
    assert (s.bowling_innings, s.balls_bowled, s.runs_conceded, s.wickets, s.maidens) == (6, 70, 83, 12, 1)
    assert count(db, HistoricalPlayerStat) == 3  # P003, P001, P004 (P001 has batting AND bowling in one row)


# ------------------------------------------------------------- idempotent
def test_reimport_creates_no_duplicates(db):
    load_all(db)
    before = {m.__name__: count(db, m) for m in (Team, Player, Season, TeamMembership, ExternalRef,
                                                  HistoricalMatchSummary, HistoricalPlayerStat)}
    for kind, text in [("teams", TEAMS), ("players", PLAYERS), ("memberships", PLAYERS),
                       ("match_summaries", MATCHES), ("player_stats", BATTING), ("player_stats", BOWLING)]:
        plan = do(db, kind, text, commit=False)
        c = plan.counts
        assert (c["create"], c["update"], c["link"], c["skipped"]) == (0, 0, 0, 0), kind
        assert c["unchanged"] == c["total"], kind
        do(db, kind, text)
    after = {m.__name__: count(db, m) for m in (Team, Player, Season, TeamMembership, ExternalRef,
                                                 HistoricalMatchSummary, HistoricalPlayerStat)}
    assert before == after


def test_names_only_file_is_also_idempotent(db):
    text = "player_name,phone\nRavi Kumar,9876543210\nSunil Pawar,\n"
    do(db, "players", text)
    plan = do(db, "players", text, commit=False)
    assert plan.counts["unchanged"] == 2 and plan.counts["create"] == 0
    do(db, "players", text)
    assert count(db, Player) == 2


def test_existing_player_is_linked_by_name_not_duplicated(db):
    services.create_player(db, {"first_name": "Mukesh", "last_name": "Botake"})
    plan = do(db, "players", "player_id,player_name,batting_hand\nP001,Mukesh Botake,LHB\n")
    assert count(db, Player) == 1 and plan.counts["update"] == 1
    p = db.scalars(select(Player)).one()
    assert p.batting_style == "left_hand"  # blank field filled
    assert db.scalars(select(ExternalRef)).one().external_id == "P001"


def test_import_never_overwrites_existing_player_data(db):
    do(db, "players", "player_id,player_name,phone\nP001,Amit Kale,9876543210\n")
    plan = do(db, "players", "player_id,player_name,phone\nP001,Amit Kale,9123456789\n")
    assert plan.counts["update"] == 0 and plan.counts["warnings"] == 1
    assert db.scalars(select(Player)).one().phone == "9876543210"


# --------------------------------------------------------------- bad files
def test_bad_rows_are_skipped_with_reasons_and_valid_rows_saved(db):
    bad = (
        "player_id,player_name,date_of_birth,phone,role\n"
        "P100,Good One,2000-01-01,9876543210,Bowler\n"
        "P101,,2000-01-01,,\n"
        "P100,Dup Id,,,\n"
        "P102,Bad Date,31/02/2026,,\n"
        "P103,Odd Role,,,Captain Cool\n"
        "P104,Bad Phone,,12,\n"
    )
    plan = do(db, "players", bad)
    by_row = {r.row_no: r for r in plan.results}
    assert [by_row[i].status for i in (2, 3, 4, 5, 6, 7)] == ["ok", "error", "error", "error", "warning", "error"]
    assert "player_name is required" in by_row[3].messages[0]
    assert "Same player_id" in by_row[4].messages[0]
    assert "not a valid date" in by_row[5].messages[0]
    assert "not recognised" in by_row[6].messages[0]
    assert plan.counts["skipped"] == 4 and plan.counts["create"] == 2
    assert sorted(p.first_name for p in db.scalars(select(Player))) == ["Good", "Odd"]
    report = importing.report_csv(plan).decode("utf-8-sig")
    assert "row,status,problem" in report and "player_name is required" in report and "P104" in report


def test_wrong_file_type_is_a_file_error_with_hint(db):
    plan = do(db, "players", TEAMS)
    assert "Missing column" in plan.file_error and "Teams" in plan.file_error and plan.results == []
    assert count(db, Player) == 0
    assert "file error" in importing.report_csv(plan).decode("utf-8-sig")


def test_unreadable_files(db):
    assert "Upload a .csv or .xlsx" in do(db, "teams", "a", filename="x.txt").file_error
    assert "empty" in do(db, "teams", "", filename="x.csv").file_error
    assert "more than once" in do(db, "teams", "team_name,team_name\nA,B\n").file_error


def test_unknown_team_and_player_are_errors_not_crashes(db):
    do(db, "players", PLAYERS)  # players exist but teams do not
    plan = do(db, "memberships", PLAYERS)
    assert plan.counts["skipped"] == 6 and "Unknown team" in plan.results[0].messages[0]
    do(db, "teams", TEAMS)
    plan = do(db, "player_stats", "player_name,runs\nNobody Here,10\n")
    assert "Unknown player" in plan.results[0].messages[0]
    plan = do(db, "match_summaries", MATCHES.replace("GOLD STAR,field", "NO SUCH TEAM,field").replace(
        ",GOLD STAR,\"Botake", ",NO SUCH TEAM,\"Botake"))
    assert plan.counts["skipped"] == 1 and "Unknown team" in plan.results[0].messages[0]


def test_membership_conflicts(db):
    do(db, "teams", TEAMS)
    do(db, "players", PLAYERS)
    text = (
        "player_id,team_id,season,jersey_no,is_captain\n"
        "P001,T01,BPL 2026,7,1\n"
        "P002,T01,BPL 2026,7,1\n"   # jersey + captain already taken -> saved with warnings
        "P001,T02,BPL 2026,,\n"     # P001 already open in T01 this season -> error
    )
    plan = do(db, "memberships", text)
    st = [r.status for r in plan.results]
    assert st == ["ok", "warning", "error"]
    assert "already" in plan.results[2].messages[0]
    row = db.scalars(select(TeamMembership).join(Player).where(Player.first_name == "Bhushan")).one()
    assert row.jersey_no is None and row.is_captain is False


# ------------------------------------------------------------------ xlsx
def test_xlsx_file_imports(db):
    openpyxl = pytest.importorskip("openpyxl")
    import io

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Team Name", "Short Name"])  # header spelling/case is normalised
    ws.append(["Mumbai Kings", "MUK"])
    ws.append(["Pune Panthers", None])
    buf = io.BytesIO()
    wb.save(buf)
    plan = do(db, "teams", buf.getvalue(), filename="teams.xlsx")
    assert plan.counts["create"] == 2
    assert sorted(t.short_name for t in db.scalars(select(Team))) == ["MUK", "PUN"]


# -------------------------------------------------------------- templates
@pytest.mark.parametrize("kind", list(KINDS))
def test_csv_template_has_exact_columns_and_three_rows(kind):
    headers, rows = read_table("t.csv", importing.template_csv(kind))
    assert headers == [c.name for c in KINDS[kind].template_columns]
    assert len(rows) == 3


@pytest.mark.parametrize("kind", list(KINDS))
def test_xlsx_template_has_exact_columns_and_three_rows(kind):
    pytest.importorskip("openpyxl")
    headers, rows = read_table("t.xlsx", importing.template_xlsx(kind))
    assert headers == [c.name for c in KINDS[kind].template_columns]
    assert len(rows) == 3


def test_filled_templates_import_without_errors_in_order(db):
    for kind in ("teams", "players", "memberships", "match_summaries", "player_stats"):
        plan = do(db, kind, importing.template_csv(kind), commit=True, season="")
        assert not plan.file_error, (kind, plan.file_error)
        assert plan.counts["skipped"] == 0 and plan.counts["create"] == 3, (kind, [r.messages for r in plan.results])
    m = db.scalars(select(HistoricalMatchSummary).where(HistoricalMatchSummary.external_id == "M003")).one()
    assert (m.team_a_balls, m.team_b_balls) == (22, 20)  # 3.4 overs = 22 balls, 3.2 = 20


# ---------------------------------------------------------------- web flow
def _login(client):
    client.post("/login", data={"pin": get_settings().admin_pin})


def _token(html):
    return re.search(r'name="token" value="([0-9a-f]{32})"', html).group(1)


def test_web_preview_confirm_and_reimport(client, session, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "import_dir", str(tmp_path))
    r = client.get("/import")
    assert r.status_code == 303  # login required
    _login(client)
    assert client.get("/import").status_code == 200
    t = client.get("/import/templates/teams.csv")
    assert t.status_code == 200 and b"team_name" in t.content
    assert client.get("/import/templates/nothing.csv").status_code == 404

    files = {"file": ("teams.csv", TEAMS.encode(), "text/csv")}
    r = client.post("/import/preview", data={"kind": "teams", "default_season": ""}, files=files)
    assert r.status_code == 200 and "Confirm import (4 rows" in r.text
    assert count(session, Team) == 0  # preview saves nothing
    token = _token(r.text)

    r = client.post("/import/commit", data={"token": token})
    assert r.status_code == 200 and "Import finished" in r.text and count(session, Team) == 4
    assert client.post("/import/commit", data={"token": token}).status_code == 303  # cannot confirm twice

    r = client.post("/import/preview", data={"kind": "teams"}, files={"file": ("teams.csv", TEAMS.encode(), "text/csv")})
    assert "Nothing to do" in r.text  # re-import: everything already there
    assert client.post("/import/commit", data={"token": "../../etc/passwd"}).status_code == 303


def test_web_problem_report_download(client, session, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "import_dir", str(tmp_path))
    _login(client)
    bad = "player_name,phone\nGood Guy,\n,123\n"
    r = client.post("/import/preview", data={"kind": "players"}, files={"file": ("p.csv", bad.encode(), "text/csv")})
    assert "will be skipped" in r.text
    token = _token(r.text)
    rep = client.get(f"/import/report/{token}.csv")
    assert rep.status_code == 200 and b"player_name is required" in rep.content
    r = client.post("/import/commit", data={"token": token})
    assert "Rows that were skipped" in r.text and count(session, Player) == 1
    assert b"player_name is required" in client.get(f"/import/report/{token}.csv").content


def test_player_profile_shows_imported_history(client, session):
    load_all(session)
    _login(client)
    mukesh = session.scalars(select(Player).where(Player.first_name == "Mukesh")).one()
    html = client.get(f"/players/{mukesh.id}").text
    assert "TRIDEV WORRIES" in html          # team history from the membership import
    assert "BPL 2026" in html and "historical" in html
    assert ">75<" in html and ">12<" in html  # runs and wickets from the old season totals
    assert client.get("/history").status_code == 200
    assert "Botakewadi" in client.get("/history").text