import csv
import io

from openpyxl import Workbook
from sqlalchemy import select

from app.models import Ball, Match, Player


def _rows(db, kind: str) -> tuple[list[str], list[list]]:
    if kind == "players":
        rows = db.scalars(select(Player).order_by(Player.id)).all()
        headers = ["id", "first_name", "last_name", "date_of_birth", "phone", "batting_style",
                   "bowling_style", "role", "is_active", "created_at"]
        data = [[p.id, p.first_name, p.last_name, p.date_of_birth, p.phone, p.batting_style,
                 p.bowling_style, p.role, p.is_active, p.created_at] for p in rows]
    elif kind == "matches":
        rows = db.scalars(select(Match).order_by(Match.id)).all()
        headers = ["id", "season_id", "team_a_id", "team_b_id", "ruleset_id", "venue",
                   "scheduled_at", "stage", "status", "toss_winner_id", "toss_decision",
                   "result_type", "winner_id", "margin_text", "player_of_match_id"]
        data = [[m.id, m.season_id, m.team_a_id, m.team_b_id, m.ruleset_id, m.venue,
                 m.scheduled_at, m.stage, m.status, m.toss_winner_id, m.toss_decision,
                 m.result_type, m.winner_id, m.margin_text, m.player_of_match_id] for m in rows]
    elif kind == "balls":
        rows = db.scalars(select(Ball).order_by(Ball.innings_id, Ball.seq_no)).all()
        headers = ["id", "innings_id", "seq_no", "over_no", "ball_in_over", "legal_ball_flag",
                   "striker_id", "non_striker_id", "bowler_id", "runs_off_bat",
                   "extra_type", "extra_runs", "is_wicket", "wicket_type", "player_out_id",
                   "fielder_id", "is_free_hit", "is_deleted", "created_at", "created_by"]
        data = [[b.id, b.innings_id, b.seq_no, b.over_no, b.ball_in_over, b.legal_ball_flag,
                 b.striker_id, b.non_striker_id, b.bowler_id, b.runs_off_bat,
                 b.extra_type, b.extra_runs, b.is_wicket, b.wicket_type, b.player_out_id,
                 b.fielder_id, b.is_free_hit, b.is_deleted, b.created_at, b.created_by] for b in rows]
    else:
        raise ValueError("Unknown export type.")
    return headers, data


def export_csv(db, kind: str) -> bytes:
    headers, data = _rows(db, kind)
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(headers)
    writer.writerows(data)
    return out.getvalue().encode("utf-8-sig")


def export_xlsx(db, kind: str) -> bytes:
    headers, data = _rows(db, kind)
    wb = Workbook()
    ws = wb.active
    ws.title = kind[:31]
    ws.append(headers)
    for row in data:
        ws.append([str(v) if v is not None and hasattr(v, "isoformat") else v for v in row])
    wb.save(out := io.BytesIO())
    return out.getvalue()
