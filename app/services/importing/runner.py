"""Orchestrates an import: read file -> plan every row (dry run) -> apply in ONE transaction."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field

from app.services import audit
from app.services.importing import (
    matches_import, memberships_import, players_import, stats_import, teams_import,
)
from app.services.importing.base import ImportContext, ReadError, RowResult
from app.services.importing.readers import read_table
from app.services.importing.resolve import Resolver, audit_user
from app.services.importing.specs import KINDS, map_columns, suggest_kind

HANDLERS = {
    "teams": teams_import,
    "players": players_import,
    "memberships": memberships_import,
    "match_summaries": matches_import,
    "player_stats": stats_import,
}


class ImportFailed(Exception):
    """The database refused the save; nothing was saved."""


@dataclass
class Plan:
    kind: str
    filename: str
    results: list[RowResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    ignored_columns: list[str] = field(default_factory=list)
    file_error: str = ""

    @property
    def counts(self) -> dict[str, int]:
        c = {"total": len(self.results), "create": 0, "update": 0, "link": 0,
             "unchanged": 0, "skipped": 0, "warnings": 0}
        for r in self.results:
            if r.status == "error":
                c["skipped"] += 1
            elif r.will_save:
                c[r.action] += 1
            elif r.status == "unchanged":
                c["unchanged"] += 1
            if r.status == "warning":
                c["warnings"] += 1
        return c

    @property
    def savable(self) -> int:
        return sum(1 for r in self.results if r.will_save)

    @property
    def has_issues(self) -> bool:
        return bool(self.file_error) or any(r.status in ("error", "warning") for r in self.results)


def build_plan(db, kind: str, filename: str, data: bytes, default_season: str = "", user: str = "admin") -> Plan:
    """Dry run: checks every row against the database and saves NOTHING."""
    plan = Plan(kind=kind, filename=filename)
    spec = KINDS[kind]
    try:
        headers, raw_rows = read_table(filename, data)
        try:
            canon, ignored = map_columns(spec, headers)
        except ReadError as e:
            hint = suggest_kind(headers)
            extra = f" This looks like a '{KINDS[hint].title}' file." if hint and hint != kind else ""
            raise ReadError(str(e) + extra)
    except ReadError as e:
        plan.file_error = str(e)
        return plan
    plan.ignored_columns = ignored
    rows = []
    for row_no, cells in raw_rows:
        rows.append((row_no, {name: cells[i] for i, name in enumerate(canon) if name}))
    ctx = ImportContext(default_season=default_season.strip(), user=user)
    plan.results = HANDLERS[kind].plan(db, rows, ctx, Resolver(db))
    for r in plan.results:
        r.finish()
    plan.notes = ctx.notes
    return plan


def commit_plan(db, kind: str, filename: str, data: bytes, default_season: str = "", user: str = "admin") -> Plan:
    """Re-checks the file against the CURRENT database, then saves every valid row in a single
    transaction. Rows with errors are skipped. If the database rejects anything, nothing is saved."""
    plan = build_plan(db, kind, filename, data, default_season, user)
    if plan.file_error:
        return plan
    ctx = ImportContext(default_season=default_season.strip(), user=user)
    try:
        HANDLERS[kind].apply(db, plan.results, ctx)
        c = plan.counts
        audit.log(db, "import", 0, "commit", None, {
            "kind": kind, "file": filename, "created": c["create"], "updated": c["update"],
            "linked": c["link"], "skipped": c["skipped"],
        }, audit_user(ctx))
        db.commit()
    except Exception as e:  # noqa: BLE001 - any failure must roll everything back
        db.rollback()
        raise ImportFailed(f"Nothing was saved because the database rejected the data: {e}") from e
    return plan


def report_csv(plan: Plan) -> bytes:
    """Rows that were skipped or need attention, with the reason, as a CSV the user can fix and re-upload."""
    rows = [r for r in plan.results if r.status in ("error", "warning")]
    columns: list[str] = []
    for r in rows:
        for k in r.raw:
            if k not in columns:
                columns.append(k)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["row", "status", "problem"] + columns)
    if plan.file_error:
        w.writerow(["", "file error", plan.file_error])
    for r in rows:
        w.writerow([r.row_no, r.status, " | ".join(r.messages)] + [r.raw.get(c, "") for c in columns])
    return buf.getvalue().encode("utf-8-sig")