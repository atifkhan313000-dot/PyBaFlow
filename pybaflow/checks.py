"""Output checks: catch bad numbers before anyone sends the report.

Add header lines to a script; after every successful run PyBaFlow opens the
Excel/CSV files the run produced and checks them:

    # @check not_blank Amount, Invoice No       - no empty cells in these columns
    # @check unique Invoice No                  - no duplicate values
    # @check balanced Debit = Credit            - column totals match (to 0.01)
    # @check positive Amount                    - no negative or zero values
    # @check rows >= 1                          - the sheet isn't empty (also <=, =, >, <)
    # @check in_period Date 2027-01-01..2027-01-31   (or: in_period Date this_month / last_month)
    # @check columns Date, Invoice No, Amount   - these headers exist
    # @check sum Amount = 125000.50             - a column total (to 0.01)

A failed check marks the run "warning" (amber) and lists the problem rows.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

CHECK_RE = re.compile(r"^\s*#\s*@check\s+(\w+)\s*(.*?)\s*$", re.I)
KINDS = {"not_blank", "unique", "balanced", "positive", "rows", "in_period", "columns", "sum"}
TOL = 0.005


@dataclass
class CheckResult:
    check: str
    ok: bool
    message: str
    file: str = ""
    rows: list = field(default_factory=list)       # Excel row numbers (header = row 1)

    def __str__(self):
        mark = "✔" if self.ok else "✘"
        where = f" [{Path(self.file).name}]" if self.file else ""
        rows = ""
        if self.rows:
            shown = ", ".join(map(str, self.rows[:12])) + (f" … (+{len(self.rows) - 12})" if len(self.rows) > 12 else "")
            rows = f"  rows: {shown}"
        return f"{mark} {self.check}{where}: {self.message}{rows}"


def parse_checks(code: str) -> list:
    """[(kind, argument_text)] from '# @check' header lines (first 120 lines)."""
    out = []
    for line in code.splitlines()[:120]:
        m = CHECK_RE.match(line)
        if m:
            out.append((m.group(1).lower(), m.group(2)))
    return out


def _cols(arg: str) -> list:
    return [c.strip() for c in arg.split(",") if c.strip()]


def _find_col(df, name: str):
    """Match a column ignoring case and extra spaces (Excel headers often have trailing spaces)."""
    want = " ".join(name.split()).lower()
    for c in df.columns:
        if " ".join(str(c).split()).lower() == want:
            return c
    return None


def _num(series):
    import pandas as pd
    s = series.astype(str).str.replace(r"[,\s]", "", regex=True).str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    s = s.str.replace(r"^(?:AED|INR|Rs\.?|₹|\$|£|€|SAR)", "", regex=True)
    return pd.to_numeric(s, errors="coerce")


def _excel_rows(idx) -> list:
    return [int(i) + 2 for i in idx]      # dataframe index 0 = Excel row 2


def _period(arg: str):
    a = arg.strip().lower()
    today = date.today()
    first = today.replace(day=1)
    if a == "this_month":
        nxt = (first + timedelta(days=32)).replace(day=1)
        return first, nxt - timedelta(days=1)
    if a == "last_month":
        end = first - timedelta(days=1)
        return end.replace(day=1), end
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\s*\.\.\s*(\d{4}-\d{2}-\d{2})", a)
    if m:
        return date.fromisoformat(m.group(1)), date.fromisoformat(m.group(2))
    raise ValueError("period must be YYYY-MM-DD..YYYY-MM-DD, this_month or last_month")


def run_check(df, kind: str, arg: str, file: str = "") -> CheckResult:
    label = f"{kind} {arg}".strip()
    try:
        if kind not in KINDS:
            return CheckResult(label, False, f"unknown check '{kind}' (use: {', '.join(sorted(KINDS))})", file)
        if kind == "rows":
            m = re.fullmatch(r"(>=|<=|=|==|>|<)\s*(\d+)", arg.strip())
            if not m:
                return CheckResult(label, False, "write it like: rows >= 1", file)
            op, n, actual = m.group(1), int(m.group(2)), len(df)
            ok = {">=": actual >= n, "<=": actual <= n, "=": actual == n, "==": actual == n,
                  ">": actual > n, "<": actual < n}[op]
            return CheckResult(label, ok, f"{actual} data rows", file)
        if kind == "columns":
            missing = [c for c in _cols(arg) if _find_col(df, c) is None]
            return CheckResult(label, not missing, "all present" if not missing else
                               f"missing: {', '.join(missing)} (found: {', '.join(map(str, df.columns))})", file)
        if kind == "balanced":
            m = re.fullmatch(r"(.+?)\s*=\s*(.+)", arg)
            if not m:
                return CheckResult(label, False, "write it like: balanced Debit = Credit", file)
            a, b = _find_col(df, m.group(1)), _find_col(df, m.group(2))
            if a is None or b is None:
                return CheckResult(label, False, "column not found", file)
            ta, tb = _num(df[a]).sum(), _num(df[b]).sum()
            diff = round(ta - tb, 2)
            return CheckResult(label, bool(abs(diff) < TOL), f"{a} {ta:,.2f} vs {b} {tb:,.2f}" + (f" (difference {diff:,.2f})" if abs(diff) >= TOL else ""), file)
        if kind == "sum":
            m = re.fullmatch(r"(.+?)\s*=\s*(-?[\d,]+(?:\.\d+)?)", arg)
            if not m:
                return CheckResult(label, False, "write it like: sum Amount = 1250.00", file)
            c = _find_col(df, m.group(1))
            if c is None:
                return CheckResult(label, False, f"column '{m.group(1)}' not found", file)
            total, want = _num(df[c]).sum(), float(m.group(2).replace(",", ""))
            return CheckResult(label, bool(abs(total - want) < TOL), f"total is {total:,.2f}", file)
        # per-column checks
        results = []
        for name in _cols(arg) if kind != "in_period" else [arg.split(None, 1)[0] if arg else ""]:
            c = _find_col(df, name)
            if c is None:
                return CheckResult(label, False, f"column '{name}' not found (found: {', '.join(map(str, df.columns))})", file)
            col = df[c]
            if kind == "not_blank":
                bad = col.isna() | (col.astype(str).str.strip() == "")
                results.append((name, list(col[bad].index)))
            elif kind == "unique":
                vals = col[col.notna() & (col.astype(str).str.strip() != "")]
                bad = vals.duplicated(keep=False)
                results.append((name, list(vals[bad].index)))
            elif kind == "positive":
                nums = _num(col)
                bad = nums.notna() & (nums <= 0)
                results.append((name, list(nums[bad].index)))
            elif kind == "in_period":
                import pandas as pd
                start, end = _period(arg.split(None, 1)[1] if len(arg.split(None, 1)) > 1 else "")
                d = pd.to_datetime(col, errors="coerce", dayfirst=True)
                bad = d.notna() & ((d.dt.date < start) | (d.dt.date > end))
                unreadable = d.isna() & col.notna()
                results.append((f"{name} {start}..{end}", list(col[bad | unreadable].index)))
        bad_rows = sorted({i for _n, idx in results for i in idx})
        if not bad_rows:
            return CheckResult(label, True, "ok", file)
        what = {"not_blank": "blank cells", "unique": "duplicate values", "positive": "zero or negative values",
                "in_period": "dates outside the period (or unreadable)"}[kind]
        return CheckResult(label, False, f"{len(bad_rows)} row(s) with {what}", file, _excel_rows(bad_rows))
    except Exception as exc:  # noqa: BLE001
        return CheckResult(label, False, f"could not run: {exc}", file)


def load_table(path):
    import pandas as pd
    p = Path(path)
    if p.suffix.lower() == ".csv":
        for enc in ("utf-8-sig", "cp1252"):
            try:
                return pd.read_csv(p, encoding=enc)
            except UnicodeDecodeError:
                continue
        return pd.read_csv(p, encoding="latin-1")
    return pd.read_excel(p)            # first sheet


def check_outputs(code: str, files: list) -> list:
    """Run the script's @check rules against each produced spreadsheet. [] if the script has none."""
    rules = parse_checks(code)
    if not rules:
        return []
    tables = [f for f in files if Path(f).suffix.lower() in (".xlsx", ".xlsm", ".xls", ".csv") and Path(f).exists()]
    if not tables:
        return [CheckResult("output", False, "the script has @check rules but produced no Excel/CSV file")]
    results = []
    for f in tables:
        try:
            df = load_table(f)
        except Exception as exc:  # noqa: BLE001
            results.append(CheckResult("open", False, f"could not open: {exc}", str(f)))
            continue
        for kind, arg in rules:
            results.append(run_check(df, kind, arg, str(f)))
    return results
