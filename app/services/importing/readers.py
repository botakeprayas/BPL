"""Read an uploaded CSV or XLSX into plain rows. No database code."""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from pathlib import Path

from app.services.importing.base import ReadError

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000


def _norm_header(h) -> str:
    s = str(h if h is not None else "").replace("\ufeff", "").strip().lower()
    return re.sub(r"[\s\-]+", "_", s)


def _cell_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat() if (v.hour, v.minute, v.second) == (0, 0, 0) else v.isoformat(sep=" ")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _read_csv(data: bytes) -> list[list[str]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")  # old Excel "CSV" files
    lines = text.splitlines()
    first = lines[0] if lines else ""
    delim = max(",;\t", key=first.count)
    if first.count(delim) == 0:
        delim = ","
    return [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), delimiter=delim)]


def _read_xlsx(data: bytes) -> list[list[str]]:
    try:
        import openpyxl  # imported here so CSV imports work even if openpyxl is missing

        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except ImportError:
        raise ReadError("Excel support needs the 'openpyxl' package (pip install -r requirements.txt).")
    except Exception:
        raise ReadError("Could not read this Excel file. Save it as .xlsx (not .xls) and try again.")
    try:
        ws = wb.active
        return [[_cell_text(c) for c in row] for row in ws.iter_rows(values_only=True)]
    finally:
        wb.close()


def read_table(filename: str, data: bytes) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """Returns (normalised headers, [(row_no, cells), ...]). Blank rows are skipped but still
    counted, so row numbers match what the person sees in Excel."""
    ext = Path(filename or "").suffix.lower()
    if ext == ".csv":
        raw = _read_csv(data)
    elif ext == ".xlsx":
        raw = _read_xlsx(data)
    else:
        raise ReadError("Upload a .csv or .xlsx file.")
    if not raw or not any(raw[0]):
        raise ReadError("The file is empty (no header row).")
    headers = [_norm_header(h) for h in raw[0]]
    seen: dict[str, int] = {}
    for h in headers:
        if h:
            seen[h] = seen.get(h, 0) + 1
    dupes = sorted(h for h, n in seen.items() if n > 1)
    if dupes:
        raise ReadError(f"Column name appears more than once: {', '.join(dupes)}.")
    rows = []
    for i, cells in enumerate(raw[1:], start=2):
        if not any(c for c in cells):
            continue
        cells = list(cells) + [""] * (len(headers) - len(cells))
        rows.append((i, cells[: len(headers)]))
    if len(rows) > MAX_ROWS:
        raise ReadError(f"Too many rows ({len(rows)}). Split the file into parts of at most {MAX_ROWS} rows.")
    return headers, rows