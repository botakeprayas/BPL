"""Import a CSV/XLSX from the command line (same engine as the web page).

Dry run (default, saves nothing):
    python scripts/import_file.py teams data/teams.csv
Save for real:
    python scripts/import_file.py players data/players.csv --commit
Other options:
    --season "BPL 2026"      season used when the file has no season column
    --report problems.csv    write skipped/warning rows to a CSV

KIND is one of: teams, players, memberships, match_summaries, player_stats
Run from the project folder (where alembic.ini is) so the .env / database are found.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import SessionLocal  # noqa: E402
from app.services import importing  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", choices=sorted(importing.KINDS))
    ap.add_argument("file")
    ap.add_argument("--season", default="")
    ap.add_argument("--commit", action="store_true", help="actually save (default is a dry run)")
    ap.add_argument("--report", help="write a problem report CSV to this path")
    args = ap.parse_args()

    path = Path(args.file)
    if not path.exists():
        print(f"File not found: {path}")
        return 2
    data = path.read_bytes()

    with SessionLocal() as db:
        try:
            if args.commit:
                plan = importing.commit_plan(db, args.kind, path.name, data, args.season, user="cli")
            else:
                plan = importing.build_plan(db, args.kind, path.name, data, args.season, user="cli")
        except importing.ImportFailed as e:
            print(e)
            return 2

    if plan.file_error:
        print(f"CANNOT IMPORT: {plan.file_error}")
        return 2
    for n in plan.notes:
        print(f"NOTE: {n}")
    for r in plan.results:
        if r.status in ("error", "warning"):
            print(f"row {r.row_no:>4}  {r.status.upper():<7} {r.label}: {' | '.join(r.messages)}")
    c = plan.counts
    mode = "SAVED" if args.commit else "DRY RUN (nothing saved; add --commit to save)"
    print(f"\n{mode}: {c['total']} rows | create {c['create']} | update {c['update']} | link {c['link']} "
          f"| already imported {c['unchanged']} | skipped {c['skipped']} | warnings {c['warnings']}")
    if args.report:
        Path(args.report).write_bytes(importing.report_csv(plan))
        print(f"Problem report written to {args.report}")
    return 1 if c["skipped"] else 0


if __name__ == "__main__":
    raise SystemExit(main())