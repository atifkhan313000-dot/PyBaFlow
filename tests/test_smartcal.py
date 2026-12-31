"""Tests for smart schedules: plain-English rules, working days, holidays."""
from datetime import date, datetime

import pytest

from pybaflow import engine, smartcal

NOW = datetime(2026, 12, 31, 21, 0)          # Thursday


@pytest.mark.parametrize("text,spec", [
    ("every day at 9:00", {"kind": "daily", "at": "09:00"}),
    ("every working day at 08:30", {"kind": "workdays", "at": "08:30"}),
    ("weekdays at 6:15 pm", {"kind": "workdays", "at": "18:15"}),
    ("every monday and thursday at 7pm", {"kind": "weekly", "weekdays": [0, 3], "at": "19:00"}),
    ("last working day of the month at 18:00", {"kind": "nth_workday", "n": -1, "at": "18:00"}),
    ("3rd working day of every month at 10am", {"kind": "nth_workday", "n": 3, "at": "10:00"}),
    ("first monday of the month at 9am", {"kind": "nth_weekday", "n": 1, "weekday": 0, "at": "09:00"}),
    ("15th of every month at 09:00", {"kind": "day_of_month", "day": 15, "roll": "previous", "at": "09:00"}),
    ("every 2 hours", {"kind": "interval", "minutes": 120}),
    ("every 30 minutes", {"kind": "interval", "minutes": 30}),
    ("12am daily", {"kind": "daily", "at": "00:00"}),
])
def test_parse_rule(text, spec):
    assert smartcal.parse_rule(text) == spec


@pytest.mark.parametrize("bad", ["", "blah blah", "every monday at 25:00", "every 0 minutes", "13pm daily"])
def test_parse_rule_errors(bad):
    with pytest.raises(smartcal.RuleError):
        smartcal.parse_rule(bad)


def test_last_working_day_skips_weekend_and_holidays():
    spec = smartcal.parse_rule("last working day of the month at 18:00")
    # Jan 2027 ends on Sunday 31 -> Friday 29
    assert smartcal.next_run(spec, NOW) == datetime(2027, 1, 29, 18, 0)
    hol = {date(2027, 1, 29)}
    assert smartcal.next_run(spec, NOW, holidays=hol) == datetime(2027, 1, 28, 18, 0)


def test_weekend_profiles_change_working_days():
    spec = smartcal.parse_rule("1st working day of the month at 9am")
    # 1 Jan 2027 is a Friday
    assert smartcal.next_run(spec, NOW, weekend=[5, 6]) == datetime(2027, 1, 1, 9, 0)
    assert smartcal.next_run(spec, NOW, weekend=[4, 5]) == datetime(2027, 1, 3, 9, 0)   # Fri-Sat weekend
    assert smartcal.next_run(spec, NOW, weekend=[5, 6], holidays={date(2027, 1, 1)}) == datetime(2027, 1, 4, 9, 0)


def test_day_of_month_rolls_to_previous_working_day():
    spec = smartcal.parse_rule("15th of every month at 09:00")
    # 15 May 2027 is a Saturday -> Friday 14
    assert smartcal.next_run(spec, datetime(2027, 5, 1)) == datetime(2027, 5, 14, 9, 0)


def test_31st_in_short_months_uses_last_day():
    spec = {"kind": "day_of_month", "day": 31, "roll": "previous", "at": "09:00"}
    assert smartcal.next_run(spec, datetime(2027, 2, 1)) == datetime(2027, 2, 26, 9, 0)   # 28 Feb is Sunday


def test_is_due_window_and_last_fire():
    spec = smartcal.parse_rule("every working day at 09:00")
    mon = datetime(2027, 1, 4, 9, 5)
    assert smartcal.is_due(spec, mon, created=datetime(2027, 1, 1))
    assert not smartcal.is_due(spec, mon, last_fire=datetime(2027, 1, 4, 9, 0, 30))
    assert not smartcal.is_due(spec, datetime(2027, 1, 4, 9, 30))          # >15 min late
    assert not smartcal.is_due(spec, datetime(2027, 1, 2, 9, 5))           # Saturday
    assert not smartcal.is_due(spec, mon, created=datetime(2027, 1, 4, 9, 3))   # made after the occurrence


def test_occurrences_and_describe():
    spec = smartcal.parse_rule("every monday and thursday at 7pm")
    occ = smartcal.occurrences(spec, NOW, 3)
    assert occ == [datetime(2027, 1, 4, 19), datetime(2027, 1, 7, 19), datetime(2027, 1, 11, 19)]
    assert smartcal.describe(spec) == "Mon, Thu at 19:00"
    assert smartcal.describe(smartcal.parse_rule("every 2 hours")) == "every 2 hours"


def test_holiday_file(tmp_path):
    f = tmp_path / "h.txt"
    f.write_text("# comment\n2027-12-02  UAE National Day\nnot a date\n\n2027-01-01\n", encoding="utf-8")
    assert smartcal.load_holidays(f) == {date(2027, 12, 2), date(2027, 1, 1)}
    assert smartcal.load_holidays(tmp_path / "missing.txt") == set()


def test_engine_rule_schedule(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "HOLIDAYS_FILE", tmp_path / "none.txt")
    s = {"enabled": 1, "kind": "rule", "spec": '{"kind": "workdays", "at": "09:00"}',
         "created": "2027-01-01 08:00:00", "last_fire": None}
    assert engine.is_due(s, datetime(2027, 1, 4, 9, 5))
    assert engine.next_run(s, datetime(2027, 1, 2, 12, 0)) == datetime(2027, 1, 4, 9, 0)
    assert engine.describe_schedule(s) == "every working day at 09:00"
    assert engine.next_run({**s, "spec": "{broken"}, datetime(2027, 1, 2)) is None


def test_database_stores_rule_spec(tmp_path):
    from pybaflow.database import Database
    db = Database(tmp_path / "x.db")
    sid = db.add_schedule({"target": "script:a.py", "kind": "rule", "spec": {"kind": "daily", "at": "07:00"}})
    row = [s for s in db.schedules() if s["id"] == sid][0]
    assert row["kind"] == "rule" and '"07:00"' in row["spec"]
    Database(tmp_path / "x.db")                       # re-open: migration must be idempotent
