"""What each kind of import file looks like. This one definition drives the download templates,
the column checks and the instructions shown to the user."""
from __future__ import annotations

import csv
import io
from collections.abc import Callable
from dataclasses import dataclass, field

from app.services.importing.base import ReadError


@dataclass(frozen=True)
class Column:
    name: str
    required: bool = False
    aliases: tuple[str, ...] = ()  # other names accepted in the uploaded file
    help: str = ""
    in_template: bool = True


@dataclass(frozen=True)
class KindSpec:
    kind: str
    title: str
    description: str
    columns: tuple[Column, ...]
    sample_rows: tuple[dict, ...]
    required_any: tuple[tuple[str, ...], ...] = ()  # each group: at least one of these columns must exist
    header_hook: Callable[[list[str]], list[str]] | None = None
    extra_help: str = field(default="")

    @property
    def template_columns(self) -> list[Column]:
        return [c for c in self.columns if c.in_template]


def _stats_header_hook(headers: list[str]) -> list[str]:
    """Old exports use a bare 'innings' column: batting file -> batting_innings, bowling file -> bowling_innings."""
    if "innings" not in headers:
        return headers
    bowling = "balls_bowled" in headers and "runs_conceded" in headers
    target = "bowling_innings" if bowling else "batting_innings"
    return [target if h == "innings" else h for h in headers]


C = Column
KINDS: dict[str, KindSpec] = {
    "teams": KindSpec(
        kind="teams",
        title="Teams",
        description="One row per team. Import this first.",
        columns=(
            C("team_name", True, ("name", "team"), "Full team name (must be unique)."),
            C("team_id", False, ("id",), "Your old system's id, e.g. T01. Lets a re-import recognise the team."),
            C("short_name", False, ("short", "code"), "Up to 10 letters. Blank = first 3 letters of the name."),
            C("color", False, ("colour",), "Hex colour like #0b5d3b. Blank = default green."),
        ),
        sample_rows=(
            {"team_id": "T01", "team_name": "SAMPLE TIGERS", "short_name": "TIG", "color": "#e67e22"},
            {"team_id": "T02", "team_name": "SAMPLE LIONS", "short_name": "LIO", "color": "#2980b9"},
            {"team_id": "T03", "team_name": "SAMPLE EAGLES", "short_name": "EAG", "color": "#27ae60"},
        ),
    ),
    "players": KindSpec(
        kind="players",
        title="Players",
        description="One row per person. Import teams first, then players. Team columns in the file "
        "are ignored here: use the Memberships import for them.",
        columns=(
            C("player_name", False, ("name", "full_name"), "Full name, e.g. 'Mukesh Botake'."),
            C("player_id", False, ("id",), "Your old system's id, e.g. P001. Lets a re-import recognise the player."),
            C("date_of_birth", False, ("dob", "birth_date"), "YYYY-MM-DD or DD/MM/YYYY."),
            C("age", False, ("age_note",), "Plain age when the birth date is unknown."),
            C("phone", False, ("mobile", "phone_number"), "7-15 digits; + - ( ) and spaces allowed."),
            C("batting_hand", False, ("batting_style", "batting"), "RHB / LHB (or Right-hand / Left-hand)."),
            C("bowling_style", False, ("bowling",), "e.g. Right-arm fast, Left-arm spin. Medium counts as pace."),
            C("role", False, ("playing_role",), "Batter, Bowler, All-rounder or Wicket-keeper."),
            C("first_name", False, (), "Only if you have no player_name column.", in_template=False),
            C("last_name", False, (), "Only if you have no player_name column.", in_template=False),
        ),
        required_any=(("player_name", "first_name"),),
        sample_rows=(
            {"player_id": "P001", "player_name": "Sample Player One", "date_of_birth": "2000-05-17",
             "phone": "9876543210", "batting_hand": "RHB", "bowling_style": "Right-arm fast", "role": "All-rounder"},
            {"player_id": "P002", "player_name": "Sample Player Two", "age": "24",
             "batting_hand": "LHB", "bowling_style": "Slow left-arm orthodox", "role": "Bowler"},
            {"player_id": "P003", "player_name": "Sample Player Three", "batting_hand": "RHB",
             "role": "Wicket-keeper"},
        ),
    ),
    "memberships": KindSpec(
        kind="memberships",
        title="Team memberships",
        description="Which player was in which team in which season. Import teams and players first. "
        "Your old players.csv (player_id, player_name, team_id, team_name) works as it is when you fill "
        "'Default season' on the import page.",
        columns=(
            C("player_name", False, ("name",), "Must match an imported player."),
            C("player_id", False, ("id",), "Old-system id of the player (preferred when you have it)."),
            C("team_name", False, ("team",), "Must match an imported team."),
            C("team_id", False, (), "Old-system id of the team."),
            C("season", False, ("tournament", "season_name"), "Season name, e.g. 'BPL 2026'. Created if missing."),
            C("jersey_no", False, ("jersey", "jersey_number"), "0-999, unique inside the team for the season."),
            C("is_captain", False, ("captain",), "1/0 or yes/no."),
            C("is_vice_captain", False, ("vice_captain",), "1/0 or yes/no."),
            C("joined_on", False, ("join_date", "from_date"), "Blank = season start date (or 1 Jan of its year)."),
            C("left_on", False, ("leave_date", "to_date"), "Fill only for a stint that already ended."),
        ),
        required_any=(("player_id", "player_name"), ("team_id", "team_name")),
        sample_rows=(
            {"player_id": "P001", "player_name": "Sample Player One", "team_id": "T01", "team_name": "SAMPLE TIGERS",
             "season": "BPL 2026", "jersey_no": "7", "is_captain": "1", "is_vice_captain": "0", "joined_on": "2026-01-10"},
            {"player_id": "P002", "player_name": "Sample Player Two", "team_id": "T01", "team_name": "SAMPLE TIGERS",
             "season": "BPL 2026", "jersey_no": "10", "is_captain": "0", "is_vice_captain": "1", "joined_on": "2026-01-10"},
            {"player_id": "P003", "player_name": "Sample Player Three", "team_id": "T02", "team_name": "SAMPLE LIONS",
             "season": "BPL 2026", "jersey_no": "18", "is_captain": "0", "is_vice_captain": "0", "joined_on": "2026-01-10"},
        ),
    ),
    "match_summaries": KindSpec(
        kind="match_summaries",
        title="Match summaries (old matches, scores only)",
        description="Old matches that have no ball-by-ball data. Teams must already exist. "
        "Overs use cricket notation: 3.4 = 3 overs 4 balls (format the cell as Text in Excel). "
        "The date is taken exactly as written (no time-zone conversion).",
        columns=(
            C("match_id", False, (), "Your old system's id, e.g. M001. Lets a re-import recognise the match."),
            C("season", False, ("tournament", "season_name"), "Season name, e.g. 'BPL 2026'. Created if missing."),
            C("date", True, ("match_date", "match_datetime_raw", "match_datetime"), "YYYY-MM-DD or DD/MM/YYYY."),
            C("stage", False, (), "league, quarter, semi or final."),
            C("venue", False, ("ground",), "Ground name."),
            C("team_a", True, ("team1",), "Team name (or its old id)."),
            C("team_b", True, ("team2",), "Team name (or its old id)."),
            C("team_a_runs", False, ("team1_runs",), "Runs scored by team A."),
            C("team_a_wickets", False, ("team1_wickets",), "Wickets lost by team A."),
            C("team_a_overs", False, ("team1_overs",), "Overs faced by team A, e.g. 4.0 or 3.4."),
            C("team_a_balls", False, ("team1_balls",), "Alternative to overs: legal balls faced.", in_template=False),
            C("team_b_runs", False, ("team2_runs",), "Runs scored by team B."),
            C("team_b_wickets", False, ("team2_wickets",), "Wickets lost by team B."),
            C("team_b_overs", False, ("team2_overs",), "Overs faced by team B."),
            C("team_b_balls", False, ("team2_balls",), "Alternative to overs: legal balls faced.", in_template=False),
            C("winner", False, ("winner_team",), "Winning team; blank for tie / no result."),
            C("result", False, (), "win, tie, no_result, abandoned or super_over."),
            C("margin", False, ("margin_text",), "e.g. 'won by 5 runs'."),
        ),
        sample_rows=(
            {"match_id": "M001", "season": "BPL 2026", "date": "2026-03-12", "stage": "final", "venue": "Sample Ground",
             "team_a": "SAMPLE TIGERS", "team_b": "SAMPLE LIONS", "team_a_runs": "38", "team_a_wickets": "2",
             "team_a_overs": "4.0", "team_b_runs": "36", "team_b_wickets": "4", "team_b_overs": "4.0",
             "winner": "SAMPLE TIGERS", "result": "win", "margin": "won by 2 runs"},
            {"match_id": "M002", "season": "BPL 2026", "date": "2026-03-10", "stage": "semi", "venue": "Sample Ground",
             "team_a": "SAMPLE LIONS", "team_b": "SAMPLE EAGLES", "team_a_runs": "45", "team_a_wickets": "3",
             "team_a_overs": "4.0", "team_b_runs": "45", "team_b_wickets": "5", "team_b_overs": "4.0",
             "winner": "", "result": "tie", "margin": ""},
            {"match_id": "M003", "season": "BPL 2026", "date": "2026-03-08", "stage": "league", "venue": "Sample Ground",
             "team_a": "SAMPLE EAGLES", "team_b": "SAMPLE TIGERS", "team_a_runs": "30", "team_a_wickets": "7",
             "team_a_overs": "3.4", "team_b_runs": "31", "team_b_wickets": "2", "team_b_overs": "3.2",
             "winner": "SAMPLE TIGERS", "result": "win", "margin": "won by 8 wickets"},
        ),
    ),
    "player_stats": KindSpec(
        kind="player_stats",
        title="Player season stats (old totals)",
        description="One row per player per season with their old career numbers. Your old "
        "season_batting_stats.csv and season_bowling_stats.csv work as they are (fill 'Default season'); "
        "import them one after the other and the numbers are merged into one row per player per season.",
        columns=(
            C("player_name", False, ("name",), "Must match an imported player."),
            C("player_id", False, ("id",), "Old-system id of the player (preferred when you have it)."),
            C("season", False, ("tournament", "season_name"), "Season name, e.g. 'BPL 2026'. Created if missing."),
            C("team_name", False, ("team",), "Team the player played for (optional)."),
            C("matches", False, (), "Matches played."),
            C("batting_innings", False, (), "Innings batted (an old file's plain 'innings' column is understood)."),
            C("not_outs", False, ("not_out",), "Times not out."),
            C("runs", False, (), "Runs scored."),
            C("balls", False, ("balls_faced",), "Balls faced."),
            C("highest_score", False, ("hs",), "Highest score."),
            C("fours", False, (), "Fours hit."),
            C("sixes", False, (), "Sixes hit."),
            C("bowling_innings", False, (), "Innings bowled."),
            C("balls_bowled", False, (), "Legal balls bowled (6 per over)."),
            C("runs_conceded", False, (), "Runs conceded."),
            C("wickets", False, (), "Wickets taken."),
            C("maidens", False, (), "Maiden overs."),
        ),
        required_any=(("player_id", "player_name"),),
        header_hook=_stats_header_hook,
        sample_rows=(
            {"player_id": "P001", "player_name": "Sample Player One", "season": "BPL 2026", "team_name": "SAMPLE TIGERS",
             "matches": "7", "batting_innings": "7", "not_outs": "2", "runs": "75", "balls": "40", "highest_score": "26",
             "fours": "17", "sixes": "0", "bowling_innings": "6", "balls_bowled": "70", "runs_conceded": "83",
             "wickets": "12", "maidens": "1"},
            {"player_id": "P002", "player_name": "Sample Player Two", "season": "BPL 2026", "team_name": "SAMPLE TIGERS",
             "matches": "8", "batting_innings": "8", "not_outs": "2", "runs": "57", "balls": "40", "highest_score": "20",
             "fours": "12", "sixes": "0", "bowling_innings": "7", "balls_bowled": "66", "runs_conceded": "104",
             "wickets": "7", "maidens": "0"},
            {"player_id": "P003", "player_name": "Sample Player Three", "season": "BPL 2026", "team_name": "SAMPLE LIONS",
             "matches": "7", "batting_innings": "6", "not_outs": "3", "runs": "106", "balls": "53", "highest_score": "33",
             "fours": "25", "sixes": "0"},
        ),
    ),
}


# ---------------------------------------------------------------- column mapping
def map_columns(spec: KindSpec, headers: list[str]):
    """Match the uploaded headers to this kind's columns (using aliases).
    Returns (canonical_name_per_position, ignored_headers). Raises ReadError on missing columns."""
    if spec.header_hook:
        headers = spec.header_hook(headers)
    lookup: dict[str, str] = {}
    for col in spec.columns:
        lookup[col.name] = col.name
    for col in spec.columns:
        for alias in col.aliases:
            lookup.setdefault(alias, col.name)
    canon: list[str | None] = []
    ignored: list[str] = []
    used: dict[str, str] = {}
    for h in headers:
        name = lookup.get(h)
        if name is None:
            canon.append(None)
            if h:
                ignored.append(h)
            continue
        if name in used:
            raise ReadError(f"Columns '{used[name]}' and '{h}' both mean '{name}'. Keep only one of them.")
        used[name] = h
        canon.append(name)
    present = set(used)
    missing = [c.name for c in spec.columns if c.required and c.name not in present]
    missing += [" or ".join(group) for group in spec.required_any if not any(n in present for n in group)]
    if missing:
        raise ReadError("Missing column(s): " + "; ".join(missing) + ".")
    return canon, ignored


def suggest_kind(headers: list[str]) -> str | None:
    """Best guess of what kind of file this is (used in the 'wrong file?' hint)."""
    best, best_score = None, 0
    for kind, spec in KINDS.items():
        names = set()
        for col in spec.columns:
            names.add(col.name)
            names.update(col.aliases)
        score = len(names & set(headers))
        if score > best_score:
            best, best_score = kind, score
    return best


# ---------------------------------------------------------------- templates
def template_csv(kind: str) -> bytes:
    spec = KINDS[kind]
    cols = [c.name for c in spec.template_columns]
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(cols)
    for row in spec.sample_rows:
        writer.writerow([row.get(c, "") for c in cols])
    return buf.getvalue().encode("utf-8-sig")  # BOM so Excel shows the text correctly


def template_xlsx(kind: str) -> bytes:
    import openpyxl

    spec = KINDS[kind]
    cols = spec.template_columns
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append([c.name for c in cols])
    for row in spec.sample_rows:
        values = []
        for c in cols:
            v = row.get(c.name, "")
            if v.isdigit() and not c.name.endswith("_overs") and c.name != "phone":
                values.append(int(v))
            else:
                values.append(v)  # text (keeps overs like 3.4 and phone numbers intact)
        ws.append(values)
    for i, c in enumerate(cols, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = max(14, len(c.name) + 2)
    notes = wb.create_sheet("Instructions")
    notes.append(["column", "required", "other accepted names", "what to put"])
    for c in spec.columns:
        if c.required:
            required = "yes"
        elif any(c.name in group for group in spec.required_any):
            required = "one of: " + " / ".join(next(g for g in spec.required_any if c.name in g))
        else:
            required = "no"
        notes.append([c.name, required, ", ".join(c.aliases), c.help])
    notes.append([])
    notes.append(["Delete the three sample rows on the 'Data' sheet and add your own."])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()