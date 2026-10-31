import json
from datetime import date, datetime

from app.models import AuditLog

_SKIP = {"created_at", "updated_at"}


def _default(o):
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    return str(o)


def _jsonable(data):
    """Round-trip through json so dates become strings; stored as real JSON, not a JSON string."""
    return json.loads(json.dumps(data, default=_default))


def snapshot(obj) -> dict:
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns if c.name not in _SKIP}


def log(db, entity: str, entity_id: int, action: str, old=None, new=None, user: str = "admin"):
    row = AuditLog(entity=entity, entity_id=entity_id, action=action, user_name=user)
    if old is not None:
        row.old_json = _jsonable(old)
    if new is not None:
        row.new_json = _jsonable(new)
    db.add(row)