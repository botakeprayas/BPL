"""Safe post-match corrections. Replays derived state after audited changes."""
from __future__ import annotations

from sqlalchemy import func, select

from app.models import AuditLog, Ball, Innings, Match, MatchPlayer, RuleSet
from app.services import audit, scoring_service
from app.services.errors import ValidationError
from app.services.revisions import clean_reason
from app.services.scoring_engine import match_result


def _match(db, match_id: int) -> Match:
    m = db.get(Match, match_id)
    if not m:
        raise ValidationError("Match not found.")
    return m


def _ensure_unlocked(m: Match) -> None:
    if m.status not in ("live", "completed", "innings_break"):
        raise ValidationError("Only live or completed matches can be corrected.")
    if m.status == "completed" and m.is_locked:
        raise ValidationError("Unlock the match before making corrections.")


def unlock_match(db, match_id: int, reason: str, user: str = "admin") -> Match:
    reason = clean_reason(reason)
    m = _match(db, match_id)
    if m.status != "completed":
        raise ValidationError("Only completed matches can be unlocked.")
    if not m.is_locked:
        raise ValidationError("This match is already unlocked.")
    old = audit.snapshot(m)
    m.is_locked = False
    db.flush()
    audit.log(db, "match", m.id, "unlock", old,
              {**audit.snapshot(m), "reason": reason}, user)
    db.commit()
    return m


def lock_match(db, match_id: int, reason: str, user: str = "admin") -> Match:
    reason = clean_reason(reason)
    m = _match(db, match_id)
    if m.status != "completed":
        raise ValidationError("Only completed matches can be locked.")
    recompute_match(db, match_id, user)
    m = db.get(Match, match_id)
    if m.is_locked:
        raise ValidationError("This match is already locked.")
    old = audit.snapshot(m)
    m.is_locked = True
    db.flush()
    audit.log(db, "match", m.id, "lock", old,
              {**audit.snapshot(m), "reason": reason}, user)
    db.commit()
    return m


def recompute_match(db, match_id: int, user: str = "admin") -> Match:
    m = _match(db, match_id)
    ctx = scoring_service.load(db, match_id)
    if ctx.states:
        for inn, state in zip(ctx.all_innings, ctx.states):
            inn.status = "completed" if state.finished else "in_progress"

        if len(ctx.states) >= 2:
            super_over = (ctx.states[2], ctx.states[3]) if len(ctx.states) >= 4 else None
            res = match_result(ctx.rules, ctx.states[0], ctx.states[1],
                               super_over=super_over, team_names=ctx.team_names)
            if res.needs_super_over:
                m.status, m.result_type = "innings_break", None
                m.winner_id, m.margin_text = None, "Super over needed"
            else:
                m.status, m.result_type = "completed", res.result_type
                m.winner_id, m.margin_text = res.winner_team_id, res.margin_text
        elif ctx.states[0].finished:
            m.status, m.result_type = "innings_break", None
            m.winner_id, m.margin_text = None, None
        else:
            m.status, m.result_type = "live", None
            m.winner_id, m.margin_text = None, None
    else:
        m.status, m.result_type = "live", None
        m.winner_id, m.margin_text = None, None
    m.player_of_match_id = None
    db.flush()
    return m


def correction_history(db, match_id: int) -> list[dict]:
    _match(db, match_id)
    match_innings = {
        i.id for i in db.scalars(select(Innings).where(Innings.match_id == match_id)).all()
    }
    match_balls = {
        b.id for b in db.scalars(
            select(Ball).join(Innings, Innings.id == Ball.innings_id)
            .where(Innings.match_id == match_id)
        ).all()
    }
    rows = db.scalars(
        select(AuditLog).where(
            ((AuditLog.entity == "match") & (AuditLog.entity_id == match_id))
            | ((AuditLog.entity == "ball") & AuditLog.entity_id.in_(match_balls))
            | ((AuditLog.entity == "innings") & AuditLog.entity_id.in_(match_innings))
        ).order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    ).all()
    return [{
        "id": r.id,
        "when": r.created_at,
        "entity": r.entity,
        "entity_id": r.entity_id,
        "action": r.action,
        "user": r.user_name,
        "old": r.old_json or {},
        "new": r.new_json or {},
        "reason": (r.new_json or {}).get("reason"),
    } for r in rows]


def edit_ball(db, match_id: int, ball_id: int, values: dict, reason: str,
              user: str = "admin") -> Ball:
    reason = clean_reason(reason)
    m = _match(db, match_id)
    _ensure_unlocked(m)
    old = db.get(Ball, ball_id)
    if not old:
        raise ValidationError("Ball not found.")
    inn = db.get(Innings, old.innings_id)
    if not inn or inn.match_id != match_id:
        raise ValidationError("Ball not found in this match.")
    if old.is_deleted:
        raise ValidationError("Deleted balls cannot be edited.")

    old_snapshot = audit.snapshot(old)
    old_seq = old.seq_no
    max_seq = db.scalar(
        select(func.max(Ball.seq_no)).where(Ball.innings_id == old.innings_id)
    ) or 0
    old.seq_no = max_seq + 1
    old.is_deleted = True
    db.flush()

    wicket_type = values.get("wicket_type") or old.wicket_type
    new = Ball(
        innings_id=old.innings_id,
        seq_no=old_seq,
        over_no=values.get("over_no", old.over_no),
        ball_in_over=values.get("ball_in_over", old.ball_in_over),
        legal_ball_flag=values.get("legal_ball_flag", old.legal_ball_flag),
        striker_id=values.get("striker_id", old.striker_id),
        non_striker_id=values.get("non_striker_id", old.non_striker_id),
        bowler_id=values.get("bowler_id", old.bowler_id),
        runs_off_bat=values.get("runs_off_bat", old.runs_off_bat),
        extra_type=values.get("extra_type", old.extra_type),
        extra_runs=values.get("extra_runs", old.extra_runs),
        wicket_type=wicket_type,
        player_out_id=values.get("player_out_id", old.player_out_id),
        fielder_id=values.get("fielder_id", old.fielder_id),
        is_free_hit=values.get("is_free_hit", old.is_free_hit),
        is_wicket=wicket_type is not None,
        created_by=user[:100],
    )
    db.add(new)
    db.flush()
    audit.log(db, "ball", old.id, "edit", old_snapshot,
              {**audit.snapshot(new), "reason": reason}, user)
    recompute_match(db, match_id, user)
    db.commit()
    return new


def insert_ball(db, match_id: int, innings_id: int, position: int, values: dict,
                reason: str, user: str = "admin") -> Ball:
    reason = clean_reason(reason)
    m = _match(db, match_id)
    _ensure_unlocked(m)
    inn = db.get(Innings, innings_id)
    if not inn or inn.match_id != match_id:
        raise ValidationError("Innings not found in this match.")
    if position < 1:
        raise ValidationError("Ball position must be at least 1.")
    striker_id = values.get("striker_id")
    bowler_id = values.get("bowler_id")
    if striker_id is None or bowler_id is None:
        raise ValidationError("Striker and bowler are required.")

    for row in db.scalars(
        select(Ball).where(Ball.innings_id == innings_id).order_by(Ball.seq_no.desc())
    ).all():
        if row.seq_no >= position:
            row.seq_no += 1
    db.flush()

    wicket_type = values.get("wicket_type") or None
    ball = Ball(
        innings_id=innings_id,
        seq_no=position,
        over_no=int(values.get("over_no") or 0),
        ball_in_over=int(values.get("ball_in_over") or 0),
        legal_ball_flag=bool(values.get("legal_ball_flag")),
        striker_id=int(striker_id),
        non_striker_id=values.get("non_striker_id"),
        bowler_id=int(bowler_id),
        runs_off_bat=int(values.get("runs_off_bat") or 0),
        extra_type=values.get("extra_type") or "none",
        extra_runs=int(values.get("extra_runs") or 0),
        wicket_type=wicket_type,
        player_out_id=values.get("player_out_id"),
        fielder_id=values.get("fielder_id"),
        is_free_hit=bool(values.get("is_free_hit")),
        is_wicket=wicket_type is not None,
        created_by=user[:100],
    )
    db.add(ball)
    db.flush()
    audit.log(db, "ball", ball.id, "insert", None,
              {**audit.snapshot(ball), "reason": reason}, user)
    recompute_match(db, match_id, user)
    db.commit()
    return ball


def delete_ball(db, match_id: int, ball_id: int, reason: str, user: str = "admin") -> Ball:
    reason = clean_reason(reason)
    m = _match(db, match_id)
    _ensure_unlocked(m)
    ball = db.get(Ball, ball_id)
    if not ball:
        raise ValidationError("Ball not found.")
    inn = db.get(Innings, ball.innings_id)
    if not inn or inn.match_id != match_id:
        raise ValidationError("Ball not found in this match.")
    if ball.is_deleted:
        raise ValidationError("This ball is already deleted.")
    old = audit.snapshot(ball)
    ball.is_deleted = True
    db.flush()
    audit.log(db, "ball", ball.id, "delete", old,
              {**audit.snapshot(ball), "reason": reason}, user)
    recompute_match(db, match_id, user)
    db.commit()
    return ball


def correct_playing_xi(db, match_id: int, team_id: int, player_ids: list[int],
                       reason: str, user: str = "admin") -> Match:
    reason = clean_reason(reason)
    m = _match(db, match_id)
    _ensure_unlocked(m)
    if team_id not in (m.team_a_id, m.team_b_id):
        raise ValidationError("Team is not in this match.")
    ids = list(dict.fromkeys(player_ids))
    required = db.get(RuleSet, m.ruleset_id).players_per_team
    if len(ids) != required:
        raise ValidationError(f"Select exactly {required} players.")

    other_team = m.team_b_id if team_id == m.team_a_id else m.team_a_id
    other_ids = {
        r.player_id for r in db.scalars(select(MatchPlayer).where(
            MatchPlayer.match_id == match_id,
            MatchPlayer.team_id == other_team,
            MatchPlayer.is_playing.is_(True),
        ))
    }
    if set(ids) & other_ids:
        raise ValidationError("A player cannot be in both teams' playing XI.")

    rows = db.scalars(select(MatchPlayer).where(
        MatchPlayer.match_id == match_id,
        MatchPlayer.team_id == team_id,
    )).all()
    old = {r.player_id: r.is_playing for r in rows}
    for order, pid in enumerate(ids, start=1):
        row = next((r for r in rows if r.player_id == pid), None)
        if row is None:
            row = MatchPlayer(match_id=match_id, team_id=team_id, player_id=pid,
                              is_substitute=False, is_playing=True)
            db.add(row)
        row.is_playing, row.batting_order = True, order
    for row in rows:
        if row.player_id not in ids:
            row.is_playing, row.batting_order = False, None
    db.flush()
    audit.log(db, "match", m.id, "correct_playing_xi",
              {"team_id": team_id, "playing": old},
              {"team_id": team_id, "playing": {pid: True for pid in ids}, "reason": reason},
              user)
    recompute_match(db, match_id, user)
    db.commit()
    return m


def correct_toss(db, match_id: int, winner_id: int, decision: str,
                 reason: str, user: str = "admin") -> Match:
    reason = clean_reason(reason)
    m = _match(db, match_id)
    _ensure_unlocked(m)
    if winner_id not in (m.team_a_id, m.team_b_id):
        raise ValidationError("Choose a team in this match.")
    if decision not in ("bat", "field"):
        raise ValidationError("Toss decision must be bat or field.")
    old = audit.snapshot(m)
    m.toss_winner_id, m.toss_decision = winner_id, decision
    other = m.team_b_id if winner_id == m.team_a_id else m.team_a_id
    batting = winner_id if decision == "bat" else other
    bowling = other if batting == winner_id else winner_id
    inn = db.scalars(select(Innings).where(
        Innings.match_id == match_id,
        Innings.innings_no == 1,
    ).limit(1)).first()
    if inn:
        inn.batting_team_id, inn.bowling_team_id = batting, bowling
    db.flush()
    audit.log(db, "match", m.id, "correct_toss", old,
              {**audit.snapshot(m), "reason": reason}, user)
    recompute_match(db, match_id, user)
    db.commit()
    return m
