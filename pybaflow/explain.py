"""Explain a failed run in plain English (offline rules, no AI, no internet).

Reads the error output of a run and returns short, practical advice such as
"Close the file in Excel and run again" or "Column 'Amount' isn't in the sheet;
the sheet has: Date, Amt, Description".
"""
from __future__ import annotations

import re

# (pattern, function(match, text) -> advice) checked in order; several can apply.
_RULES = []


def rule(pattern, flags=re.I):
    def deco(fn):
        _RULES.append((re.compile(pattern, flags), fn))
        return fn
    return deco


@rule(r"PermissionError: \[Errno 13\] Permission denied: '([^']+\.(?:xlsx|xlsm|xls|csv|docx|pdf))'")
def _locked(m, _t):
    return (f"The file '{m.group(1)}' is open in another program (usually Excel). "
            "Close it, then run again.")


@rule(r"PermissionError: \[(?:Errno 13|WinError 5|WinError 32)\][^\n]*?'([^']+)'")
def _perm(m, _t):
    return (f"Windows refused access to '{m.group(1)}'. The file may be open elsewhere, read-only, "
            "or in a protected folder (e.g. Program Files). Close it or choose another folder.")


@rule(r"FileNotFoundError: \[(?:Errno 2|WinError 2|WinError 3)\][^\n]*?'([^']+)'")
def _missing(m, _t):
    p = m.group(1)
    tip = " Check the spelling and that the drive is connected."
    if "\\\\" in p or ":\\" in p or "/" in p:
        tip += " Tip: copy the path from File Explorer's address bar."
    return f"The file or folder '{p}' was not found.{tip}"


@rule(r"ModuleNotFoundError: No module named '([\w.]+)'")
def _module(m, _t):
    mod = m.group(1).split(".")[0]
    return (f"The package '{mod}' is not installed. Open Env Health Check and install it "
            f"(PyBaFlow checks the name for look-alike fakes first).")


@rule(r"KeyError: '([^']+)'")
def _key(m, t):
    cols = re.search(r"(?:Columns?(?: found)?|Index)\s*[:\(]\s*\[?([^\n\]]{3,300})", t)
    extra = f" The data has: {cols.group(1).strip()}." if cols else ""
    return (f"'{m.group(1)}' was not found. If it's a column name, check spelling, spaces and capital "
            f"letters (Excel headers often have a trailing space).{extra}")


@rule(r"ValueError: Worksheet named '([^']+)' not found|Worksheet ([^\n]+) does not exist")
def _sheet(m, _t):
    return f"The sheet '{m.group(1) or m.group(2)}' does not exist in that workbook. Check the tab name."


@rule(r"zipfile\.BadZipFile|File is not a zip file|InvalidFileException")
def _badxlsx(_m, _t):
    return ("The Excel file looks damaged or is not really .xlsx (maybe an old .xls or a CSV renamed). "
            "Open it in Excel and 'Save As' .xlsx.")


@rule(r"xlrd\.biffh\.XLRDError|Excel xlsx file; not supported|Missing optional dependency 'xlrd'")
def _xls(_m, _t):
    return "Old .xls files need the 'xlrd' package, or save the file as .xlsx in Excel."


@rule(r"UnicodeDecodeError: '([\w-]+)' codec")
def _encoding(m, _t):
    return (f"The text file is not in {m.group(1)} encoding. For CSVs from Excel or Tally try "
            "encoding='utf-8-sig' or encoding='cp1252' when reading.")


@rule(r"MemoryError|Unable to allocate")
def _memory(_m, _t):
    return "The computer ran out of memory. Close other programs, or read the file in chunks / fewer columns."


@rule(r"(?:ConnectionError|ConnectTimeout|ReadTimeout|getaddrinfo failed|Max retries exceeded|SSLError)")
def _network(_m, _t):
    return "The internet connection failed or the website did not answer. Check Wi-Fi/VPN and try again."


@rule(r"HTTPError: (\d{3})|status code (\d{3})|(\d{3}) Client Error")
def _http(m, _t):
    code = next(g for g in m.groups() if g)
    meaning = {"401": "the login or API key is wrong or expired", "403": "access is not allowed",
               "404": "the address does not exist", "429": "too many requests - wait and retry",
               "500": "the website itself has a problem"}.get(code, "the website refused the request")
    return f"The website answered {code}: {meaning}."


@rule(r"SyntaxError: ([^\n]+)")
def _syntax(m, t):
    line = re.search(r'File "[^"]+", line (\d+)', t)
    where = f" on line {line.group(1)}" if line else ""
    return (f"The script has a typing mistake{where}: {m.group(1).strip()}. Open it in the Script Builder; "
            "the lint check shows the exact spot.")


@rule(r"IndentationError|TabError")
def _indent(_m, _t):
    return "The script mixes spaces and tabs or has wrong indentation. Use 'Format' in the Script Builder."


@rule(r"NameError: name '(\w+)' is not defined")
def _name(m, _t):
    return f"'{m.group(1)}' is used before it is created or imported (check spelling and missing imports)."


@rule(r"TypeError: unsupported operand type\(s\)[^\n]*'str'|could not convert string to float: '([^']*)'")
def _numbers(m, _t):
    val = m.group(1) if m.lastindex else None
    v = f" (e.g. '{val}')" if val is not None else ""
    return ("Some numbers are stored as text" + v + ". Clean them first, e.g. "
            "pd.to_numeric(df['Amount'].str.replace(',', ''), errors='coerce').")


@rule(r"(?:OutOfBoundsDatetime|time data '([^']+)' does not match format|Unknown string format)")
def _dates(m, _t):
    v = f" ('{m.group(1)}')" if m.lastindex and m.group(1) else ""
    return ("A date could not be read" + v + ". Indian/UAE dates are day-first: use dayfirst=True or an "
            "explicit format like '%d/%m/%Y'.")


@rule(r"pywintypes\.com_error|-2147352567|0x800A03EC|Run-time error '1004'")
def _excel_com(_m, _t):
    return ("Excel itself refused the command (error 1004). Common causes: the workbook or sheet is protected, "
            "a range name is wrong, or a dialog box is open in Excel.")


@rule(r"Trust access to the VBA project object model|Programmatic access to Visual Basic Project is not trusted")
def _vba_trust(_m, _t):
    return ("Excel blocks code from importing macros. You can allow it in Trust Center, but only on a PC "
            "where you trust every macro you run.")


@rule(r"killed - timeout reached|TimeoutExpired")
def _timeout(_m, _t):
    return "The run took longer than the time limit. Raise 'Run timeout' in Settings or check for a stuck loop."


@rule(r"Blocked by Script Guard")
def _blocked(_m, _t):
    return "Script Guard stopped this run because of high-risk patterns. Read the findings at the top of the log."


@rule(r"OSError: \[Errno 28\]|No space left on device|There is not enough space on the disk")
def _disk(_m, _t):
    return "The disk is full. Free some space (Downloads, Temp, Recycle Bin) and run again."


def explain(stderr: str, stdout: str = "", exit_code=None, status: str = "") -> list:
    """Return a list of plain-English tips (most specific first). Empty list = nothing recognised."""
    text = (stderr or "") + "\n" + (stdout or "")
    if status == "timeout":
        text += "\nkilled - timeout reached"
    tips, seen = [], set()
    # look at the LAST traceback first: it is the real error
    for pat, fn in _RULES:
        m = None
        for m in pat.finditer(text):
            pass
        if m:
            tip = fn(m, text)
            if tip and tip not in seen:
                seen.add(tip)
                tips.append(tip)
        if len(tips) >= 3:
            break
    if not tips and status == "failed":
        last = [ln for ln in (stderr or "").strip().splitlines() if ln.strip()]
        if last:
            tips.append(f"The script stopped with: {last[-1].strip()[:200]}")
        elif exit_code not in (None, 0):
            tips.append(f"The script exited with code {exit_code} without printing an error.")
    return tips
