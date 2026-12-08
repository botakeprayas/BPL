"""One active scorer per match. A lock belongs to a login session and expires when it goes idle."""
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select

from app.models import ScorerLock


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass
class LockResult:
    ok: bool
    holder_label: str
    idle_seconds: int


def acquire(db, match_id: int, owner_id: str, label: str, *, ttl: int, now: datetime | None = None,
            force: bool = False) -> LockResult:
    """Take (or refresh) the lock. Succeeds if the match is unlocked, the lock is already yours, the holder
    has been idle for more than `ttl` seconds, or `force` is set (admin take-over). Caller commits."""
    now = now or utcnow()
    row = db.scalar(select(ScorerLock).where(ScorerLock.match_id == match_id))
    if row is None:
        db.add(ScorerLock(match_id=match_id, owner_id=owner_id, owner_label=label, acquired_at=now, heartbeat_at=now))
        db.flush()
        return LockResult(True, label, 0)
    idle = int((now - row.heartbeat_at).total_seconds())
    if row.owner_id == owner_id or idle > ttl or force:
        if row.owner_id != owner_id:
            row.acquired_at = now
        row.owner_id, row.owner_label, row.heartbeat_at = owner_id, label, now
        db.flush()
        return LockResult(True, label, 0)
    return LockResult(False, row.owner_label, idle)


def release(db, match_id: int, owner_id: str) -> None:
    row = db.scalar(select(ScorerLock).where(ScorerLock.match_id == match_id, ScorerLock.owner_id == owner_id))
    if row is not None:
        db.delete(row)
        db.flush()