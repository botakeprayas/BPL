"""Shared types and small parsers for the import pipeline (no database code here)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date


class ReadError(Exception):
    """The whole file is unusable (wrong format, missing columns...). Nothing is imported."""


class RowError(Exception):
    """One row is unusable. The row is skipped and the message is shown to the user."""


@dataclass
class RowResult:
    row_no: int  # row number as seen in Excel (header = row 1, first data row = row 2)
    raw: dict
    label: str = ""
    status: str = "ok"  # ok | warning | error | unchanged
    action: str = "none"  # create | update | link | none
    messages: list[str] = field(default_factory=list)
    payload: dict = field(default_factory=dict)

    def warn(self, msg: str) -> None:
        self.messages.append(msg)
        if self.status == "ok":
            self.status = "warning"

    def info(self, msg: str) -> None:
        self.messages.append(msg)

    def fail(self, msg: str) -> None:
        self.messages.append(msg)
        self.status = "error"
        self.action = "none"
        self.payload = {}

    def finish(self) -> None:
        if self.action == "none" and self.status == "ok":
            self.status = "unchanged"

    @property
    def will_save(self) -> bool:
        return self.status in ("ok", "warning") and self.action != "none"


@dataclass
class ImportContext:
    default_season: str = ""  # used when the file has no season column
    user: str = "admin"
    notes: list[str] = field(default_factory=list)
    season_cache: dict = field(default_factory=dict)

    def note(self, msg: str) -> None:
        if msg not in self.notes:
            self.notes.append(msg)


# ------------------------------------------------------------------ parsers
def norm(s) -> str:
    return " ".join(str(s if s is not None else "").split())


def split_name(full: str) -> tuple[str, str]:
    """'Mukesh Botake' -> ('Mukesh', 'Botake'); 'Vaibhav' -> ('Vaibhav', '')."""
    parts = norm(full).split(" ")
    if len(parts) == 1:
        return parts[0], ""
    return " ".join(parts[:-1]), parts[-1]


def season_year(name: str) -> int | None:
    m = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", name or "")
    return int(m.group(1)) if m else None


def parse_int(value, label: str, minimum: int | None = 0, maximum: int | None = None) -> int | None:
    v = norm(value)
    if not v:
        return None
    if re.fullmatch(r"-?\d+\.0+", v):  # Excel often turns 7 into 7.0
        v = v.split(".")[0]
    if not re.fullmatch(r"-?\d+", v):
        raise RowError(f"{label} must be a whole number (got '{v}').")
    n = int(v)
    if minimum is not None and n < minimum:
        raise RowError(f"{label} cannot be below {minimum}.")
    if maximum is not None and n > maximum:
        raise RowError(f"{label} cannot be above {maximum}.")
    return n


_TRUE = {"1", "true", "yes", "y", "x"}
_FALSE = {"0", "false", "no", "n"}


def parse_bool(value, label: str) -> bool | None:
    v = norm(value).lower()
    if not v:
        return None
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    raise RowError(f"{label} must be 1/0 or yes/no (got '{v}').")


_ISO = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})")
_DMY = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})")


def parse_date_text(value, label: str) -> date | None:
    """Accepts 2026-03-12, 2026-03-12 23:38 UTC, 12/03/2026 (day first). The date is taken exactly
    as written: no time-zone conversion."""
    v = norm(value)
    if not v:
        return None
    try:
        m = _ISO.match(v)
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        m = _DMY.match(v)
        if m:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        pass
    raise RowError(f"{label} '{v}' is not a valid date (use YYYY-MM-DD or DD/MM/YYYY).")


def parse_overs(value, label: str) -> int | None:
    """Cricket notation -> legal balls. '4' or '4.0' = 24 balls, '3.4' = 22 balls (3 overs 4 balls)."""
    v = norm(value)
    if not v:
        return None
    m = re.fullmatch(r"(\d+)(?:\.(\d+))?", v)
    if not m:
        raise RowError(f"{label} '{v}' is not valid (examples: 4, 4.0, 3.4).")
    overs, part = int(m.group(1)), m.group(2)
    if part is None:
        return overs * 6
    balls = int(part)
    if balls > 5:
        raise RowError(f"{label} '{v}': the number after the dot is balls (0-5), e.g. 3.4 = 3 overs 4 balls.")
    return overs * 6 + balls