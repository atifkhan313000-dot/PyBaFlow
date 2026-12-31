"""Excel / CSV diff: see exactly which cells a run changed (offline).

    diff_files(old, new) -> DiffResult   (cell-level for .xlsx/.xlsm, row-level for .csv)

Used after a run: PyBaFlow compares each changed spreadsheet with its snapshot copy
("Show what changed"). Also works on any two files from the command line:
    python -m pybaflow diff before.xlsx after.xlsx
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

MAX_CHANGES = 2000


@dataclass
class DiffResult:
    sheets_added: list = field(default_factory=list)
    sheets_removed: list = field(default_factory=list)
    changes: list = field(default_factory=list)       # (sheet, cell, old, new)
    row_counts: dict = field(default_factory=dict)    # sheet -> (old_rows, new_rows)
    truncated: bool = False

    @property
    def same(self) -> bool:
        return not (self.sheets_added or self.sheets_removed or self.changes)

    def summary(self, limit: int = 40) -> str:
        if self.same:
            return "No differences."
        out = []
        for s in self.sheets_added:
            out.append(f"+ sheet added: {s}")
        for s in self.sheets_removed:
            out.append(f"- sheet removed: {s}")
        for s, (a, b) in self.row_counts.items():
            if a != b:
                out.append(f"~ {s}: rows {a} -> {b} ({b - a:+d})")
        n = len(self.changes)
        out.append(f"{n}{'+' if self.truncated else ''} cell(s) changed")
        for sheet, cell, old, new in self.changes[:limit]:
            out.append(f"  {sheet}!{cell}: {_show(old)} -> {_show(new)}")
        if n > limit:
            out.append(f"  ... and {n - limit} more")
        return "\n".join(out)


def _show(v) -> str:
    if v is None or v == "":
        return "(empty)"
    s = str(v)
    return repr(s[:60] + ("..." if len(s) > 60 else "")) if isinstance(v, str) else s


def _norm(v):
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str):
        return v.strip() if v.strip() else None
    return v


def _col_letter(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _xlsx_sheets(path):
    from openpyxl import load_workbook
    with open(path, "rb") as f:            # file object: works for snapshot copies without an extension
        wb = load_workbook(f, read_only=True, data_only=True)
        try:
            return {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
        finally:
            wb.close()


def _csv_sheets(path):
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            with open(path, newline="", encoding=enc) as f:
                return {Path(path).name: [row for row in csv.reader(f)]}
        except UnicodeDecodeError:
            continue
    return {Path(path).name: []}


def _load(path, ext=None):
    ext = (ext or Path(path).suffix).lower()
    if ext in (".xlsx", ".xlsm"):
        return _xlsx_sheets(path)
    if ext in (".csv", ".txt"):
        return _csv_sheets(path)
    raise ValueError(f"Can't compare {ext} files (use .xlsx, .xlsm or .csv)")


def diff_files(old, new, ext: str | None = None) -> DiffResult:
    """ext: file type to assume when a path has no extension (snapshot copies), e.g. '.xlsx'."""
    a, b = _load(old, ext or Path(new).suffix), _load(new, ext)
    res = DiffResult(sheets_added=[s for s in b if s not in a], sheets_removed=[s for s in a if s not in b])
    if len(a) == 1 and len(b) == 1 and not set(a) & set(b):     # CSVs with different names
        a = {"data": next(iter(a.values()))}
        b = {"data": next(iter(b.values()))}
        res.sheets_added, res.sheets_removed = [], []
    for sheet in [s for s in a if s in b]:
        ra, rb = a[sheet], b[sheet]
        res.row_counts[sheet] = (len(ra), len(rb))
        for r in range(max(len(ra), len(rb))):
            rowa = ra[r] if r < len(ra) else []
            rowb = rb[r] if r < len(rb) else []
            for c in range(max(len(rowa), len(rowb))):
                va = _norm(rowa[c]) if c < len(rowa) else None
                vb = _norm(rowb[c]) if c < len(rowb) else None
                if va != vb:
                    if len(res.changes) >= MAX_CHANGES:
                        res.truncated = True
                        return res
                    res.changes.append((sheet, f"{_col_letter(c + 1)}{r + 1}", va, vb))
    return res
