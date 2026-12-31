"""Smart schedules: working days, holidays and plain-English rules (offline, no AI).

Windows Task Scheduler can't say "4th working day of the month" or "skip public
holidays". This module can, and it understands rules typed in plain words:

    every day at 9:00
    every working day at 08:30
    every monday and thursday at 7pm
    last working day of the month at 18:00
    3rd working day of every month at 10am
    first monday of the month at 9
    15th of every month at 09:00          (moves to the previous working day if it's a weekend)
    every 2 hours
    every 30 minutes

A rule is stored as a small JSON dict ("spec"), so it is easy to test and to show.
Weekends follow a country profile (UAE/UK/India: Sat-Sun; or custom), and holidays
come from a plain list of dates the user can edit (one YYYY-MM-DD per line).
"""
from __future__ import annotations

import calendar
import json
import re
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

WEEKDAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DAY_ALIASES = {n[:3]: i for i, n in enumerate(WEEKDAY_NAMES)}
_DAY_ALIASES.update({n: i for i, n in enumerate(WEEKDAY_NAMES)})
_DAY_ALIASES.update({"tues": 1, "wed": 2, "weds": 2, "thur": 3, "thurs": 3})

# weekend profiles: weekday numbers (Mon=0 ... Sun=6)
WEEKEND_PROFILES = {
    "Sat-Sun (UAE, UK, India offices)": [5, 6],
    "Fri-Sat (Saudi Arabia, Qatar, Kuwait)": [4, 5],
    "Sunday only (many Indian shops)": [6],
    "Friday only": [4],
    "No weekend": [],
}
DEFAULT_WEEKEND = [5, 6]

_ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4,
             "fifth": 5, "5th": 5, "last": -1}


class RuleError(ValueError):
    """The text could not be understood as a schedule."""


# ---- holidays -------------------------------------------------------------------
def load_holidays(path: Path | str | None) -> set:
    """Read holidays from a text file: one YYYY-MM-DD per line, '#' starts a comment."""
    out: set = set()
    if not path:
        return out
    p = Path(path)
    if not p.is_file():
        return out
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        try:
            out.add(date.fromisoformat(line[:10]))
        except ValueError:
            continue
    return out


def is_working_day(d: date, weekend=DEFAULT_WEEKEND, holidays: set = frozenset()) -> bool:
    return d.weekday() not in weekend and d not in holidays


def working_days_in_month(year: int, month: int, weekend=DEFAULT_WEEKEND, holidays: set = frozenset()) -> list:
    n = calendar.monthrange(year, month)[1]
    return [date(year, month, d) for d in range(1, n + 1)
            if is_working_day(date(year, month, d), weekend, holidays)]


# ---- parsing -------------------------------------------------------------------
_TIME_RE = re.compile(r"\b(?:at\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\b")


def _parse_time(text: str):
    """Find a time in the text. Returns ('HH:MM', text_without_time) or (None, text)."""
    for m in _TIME_RE.finditer(text):
        h, mnt, ap = m.group(1), m.group(2), m.group(3)
        before = text[:m.start()]
        # skip numbers that are clearly not times ("3rd", "15th", "every 2 hours")
        after = text[m.end():m.end() + 8]
        if re.match(r"\s*(st|nd|rd|th|hours?|hrs?|minutes?|mins?|days?)\b", after) or \
                re.match(r"(st|nd|rd|th)\b", text[m.end():m.end() + 2]):
            continue
        if not (mnt or ap or "at" in m.group(0)):
            continue
        hour, minute = int(h), int(mnt or 0)
        if ap:
            if hour > 12 or hour == 0:
                raise RuleError(f"'{m.group(0).strip()}' is not a valid time")
            hour = hour % 12 + (12 if ap == "pm" else 0)
        if hour > 23 or minute > 59:
            raise RuleError(f"'{m.group(0).strip()}' is not a valid time")
        return f"{hour:02d}:{minute:02d}", (before + " " + text[m.end():]).strip()
    return None, text


def parse_rule(text: str) -> dict:
    """Turn plain English into a schedule spec dict. Raises RuleError with a helpful message."""
    raw = " ".join(text.lower().replace(",", " ").split())
    if not raw:
        raise RuleError("Type a rule, for example: last working day of the month at 18:00")
    m = re.fullmatch(r"every\s+(\d+)\s*(minutes?|mins?|hours?|hrs?)", raw)
    if m:
        n = int(m.group(1))
        mins = n * 60 if m.group(2).startswith(("h",)) else n
        if mins < 1:
            raise RuleError("The interval must be at least 1 minute")
        return {"kind": "interval", "minutes": mins}
    if raw in ("hourly", "every hour"):
        return {"kind": "interval", "minutes": 60}
    at, rest = _parse_time(raw)
    at = at or "09:00"
    rest = re.sub(r"\b(at|on|of|the|every|each|month|months|monthly|please|run)\b", " ", rest)
    rest = " ".join(rest.split())

    # Nth / last working day of the month
    m = re.fullmatch(r"(first|second|third|fourth|fifth|last|\d+(?:st|nd|rd|th)?)\s+(?:working|business|work)\s+day", rest)
    if m:
        tok = m.group(1)
        n = _ORDINALS.get(tok) or int(re.sub(r"\D", "", tok))
        if n == 0 or n > 23:
            raise RuleError("A month has at most about 23 working days")
        return {"kind": "nth_workday", "n": n, "at": at}
    # Nth / last <weekday> of the month
    m = re.fullmatch(r"(first|second|third|fourth|fifth|last|1st|2nd|3rd|4th|5th)\s+([a-z]+)", rest)
    if m and m.group(2) in _DAY_ALIASES:
        return {"kind": "nth_weekday", "n": _ORDINALS[m.group(1)], "weekday": _DAY_ALIASES[m.group(2)], "at": at}
    # day N of the month
    m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?(?:\s+day)?", rest)
    if m and ("month" in raw or "monthly" in raw):
        d = int(m.group(1))
        if not 1 <= d <= 31:
            raise RuleError("The day of the month must be between 1 and 31")
        roll = "next" if "next working" in raw else "previous"
        return {"kind": "day_of_month", "day": d, "roll": roll, "at": at}
    if rest in ("last day",):
        return {"kind": "nth_calendar_day", "n": -1, "at": at}
    # working days / weekdays
    if rest in ("working day", "working days", "business day", "business days", "workday", "workdays",
                "weekday", "weekdays"):
        return {"kind": "workdays", "at": at}
    if rest in ("day", "days", "daily", ""):
        return {"kind": "daily", "at": at}
    # list of weekdays
    words = [w for w in re.split(r"\s+|\band\b", rest) if w and w != "and"]
    if words and all(w.rstrip("s") in _DAY_ALIASES or w in _DAY_ALIASES for w in words):
        days = sorted({_DAY_ALIASES.get(w, _DAY_ALIASES.get(w.rstrip("s"))) for w in words})
        return {"kind": "weekly", "weekdays": days, "at": at}
    raise RuleError(
        "Sorry, I didn't understand that. Try: 'every working day at 9am', "
        "'last working day of the month at 18:00', '3rd working day of every month at 10am', "
        "'every monday and thursday at 7pm', '15th of every month at 09:00' or 'every 2 hours'.")


# ---- describing ----------------------------------------------------------------
def _ord(n: int) -> str:
    if n == -1:
        return "last"
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def describe(spec: dict) -> str:
    k, at = spec.get("kind"), spec.get("at", "09:00")
    if k == "interval":
        m = spec["minutes"]
        return f"every {m // 60} hour{'s' if m // 60 != 1 else ''}" if m % 60 == 0 else f"every {m} min"
    if k == "daily":
        return f"every day at {at}"
    if k == "workdays":
        return f"every working day at {at}"
    if k == "weekly":
        return ", ".join(WEEKDAY_NAMES[d][:3].title() for d in spec["weekdays"]) + f" at {at}"
    if k == "nth_workday":
        return f"{_ord(spec['n'])} working day of the month at {at}"
    if k == "nth_weekday":
        return f"{_ord(spec['n'])} {WEEKDAY_NAMES[spec['weekday']].title()} of the month at {at}"
    if k == "day_of_month":
        return f"{_ord(spec['day'])} of the month at {at} ({spec.get('roll', 'previous')} working day if closed)"
    if k == "nth_calendar_day":
        return f"last day of the month at {at}"
    return json.dumps(spec)


# ---- occurrences ---------------------------------------------------------------
def _at(spec) -> dtime:
    h, m = (spec.get("at") or "09:00").split(":")
    return dtime(int(h), int(m))


def _month_occurrence(spec: dict, year: int, month: int, weekend, holidays):
    k = spec["kind"]
    if k == "nth_workday":
        days = working_days_in_month(year, month, weekend, holidays)
        n = spec["n"]
        if not days or (n > 0 and n > len(days)):
            return None
        return days[n - 1] if n > 0 else days[-1]
    if k == "nth_weekday":
        wd, n = spec["weekday"], spec["n"]
        cands = [date(year, month, d) for d in range(1, calendar.monthrange(year, month)[1] + 1)
                 if date(year, month, d).weekday() == wd]
        if n > len(cands):
            return None
        return cands[n - 1] if n > 0 else cands[-1]
    if k == "day_of_month":
        last = calendar.monthrange(year, month)[1]
        d = date(year, month, min(spec["day"], last))
        step = 1 if spec.get("roll") == "next" else -1
        for _ in range(15):
            if is_working_day(d, weekend, holidays):
                return d
            d += timedelta(days=step)
        return None
    if k == "nth_calendar_day":
        return date(year, month, calendar.monthrange(year, month)[1])
    raise RuleError(f"not a monthly rule: {k}")


def occurrences(spec: dict, start: datetime, count: int = 5, weekend=DEFAULT_WEEKEND,
                holidays: set = frozenset(), last_fire: datetime | None = None) -> list:
    """The next `count` run times strictly after `start` (and after last_fire, if given)."""
    out: list = []
    after = max(start, last_fire) if last_fire else start
    k = spec["kind"]
    if k == "interval":
        base = last_fire or start
        t = base + timedelta(minutes=spec["minutes"])
        while t <= start:
            t += timedelta(minutes=spec["minutes"])
        return [t + timedelta(minutes=spec["minutes"] * i) for i in range(count)]
    t_at = _at(spec)
    if k in ("daily", "workdays", "weekly"):
        d = after.date()
        for _ in range(800):
            ok = (k == "daily" or (k == "workdays" and is_working_day(d, weekend, holidays))
                  or (k == "weekly" and d.weekday() in spec["weekdays"]))
            cand = datetime.combine(d, t_at)
            if ok and cand > after:
                out.append(cand)
                if len(out) >= count:
                    break
            d += timedelta(days=1)
        return out
    y, mth = after.year, after.month
    for _ in range(60):
        d = _month_occurrence(spec, y, mth, weekend, holidays)
        if d:
            cand = datetime.combine(d, t_at)
            if cand > after:
                out.append(cand)
                if len(out) >= count:
                    break
        y, mth = (y + 1, 1) if mth == 12 else (y, mth + 1)
    return out


def next_run(spec: dict, now: datetime, weekend=DEFAULT_WEEKEND, holidays: set = frozenset(),
             last_fire: datetime | None = None):
    occ = occurrences(spec, now, 1, weekend, holidays, last_fire)
    return occ[0] if occ else None


def is_due(spec: dict, now: datetime, weekend=DEFAULT_WEEKEND, holidays: set = frozenset(),
           last_fire: datetime | None = None, created: datetime | None = None,
           grace: timedelta = timedelta(minutes=15)) -> bool:
    """True when an occurrence happened in the last `grace` minutes and hasn't fired yet."""
    if spec["kind"] == "interval":
        base = last_fire or created or now
        return now - base >= timedelta(minutes=spec["minutes"])
    window_start = now - grace
    if created and created > window_start:
        window_start = created
    if last_fire and last_fire >= window_start:
        window_start = last_fire
    occ = occurrences(spec, window_start, 1, weekend, holidays)
    return bool(occ) and occ[0] <= now
