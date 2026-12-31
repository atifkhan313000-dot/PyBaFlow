"""Tests for the headless core: run with  python -m pytest  (no window opens)."""
import sys
from datetime import datetime


from pybaflow import config, engine, security, util
from pybaflow.database import Database
from pybaflow.engine import RunResult, ScriptRunner


# ---- parameter detection ----------------------------------------------------
ARGPARSE_SCRIPT = '''
import argparse
ap = argparse.ArgumentParser()
ap.add_argument("--input-folder", help="where the files are")
ap.add_argument("--rows", type=int, default=10)
ap.add_argument("--dry-run", action="store_true")
ap.add_argument("--mode", choices=["fast", "safe"], default="safe")
ap.add_argument("report_name")
'''

HEADER_SCRIPT = '''# @param month: str = Jan -- which month
# @param limit: int = 5
# @param weird: banana = x
print("hi")
'''


def by_name(params):
    return {p.name: p for p in params}


def test_parse_params_argparse():
    p = by_name(engine.parse_params(ARGPARSE_SCRIPT))
    assert set(p) == {"input_folder", "rows", "dry_run", "mode", "report_name"}
    assert p["input_folder"].type == "folder" and p["input_folder"].flag == "--input-folder"
    assert p["rows"].type == "int" and p["rows"].default == "10"
    assert p["dry_run"].type == "bool" and p["dry_run"].action == "store_true"
    assert p["mode"].choices == ["fast", "safe"]
    assert p["report_name"].required and p["report_name"].flag is None


def test_parse_params_header_lines():
    p = by_name(engine.parse_params(HEADER_SCRIPT))
    assert p["month"].default == "Jan" and p["month"].help == "which month"
    assert p["limit"].type == "int" and p["limit"].default == "5"
    assert p["weird"].type == "str"          # unknown types fall back to text
    assert all(x.source == "header" for x in p.values())


def test_parse_params_survives_syntax_errors():
    assert engine.parse_params("def broken(:\n# @param a = 1") [0].name == "a"


def test_build_cli_and_env():
    params = engine.parse_params(ARGPARSE_SCRIPT)
    cli = engine.build_cli(params, {"input_folder": "C:/x", "dry_run": "true", "report_name": "r1"})
    assert cli[0] == "r1"                                  # positionals first
    assert cli[cli.index("--input-folder") + 1] == "C:/x"
    assert "--dry-run" in cli
    assert cli[cli.index("--rows") + 1] == "10"           # defaults are passed on
    assert "--dry-run" not in engine.build_cli(params, {"report_name": "r1"})
    env = engine.build_param_env(engine.parse_params(HEADER_SCRIPT), {"month": "Feb"})
    assert env == {"FP_PARAM_MONTH": "Feb", "FP_PARAM_LIMIT": "5", "FP_PARAM_WEIRD": "x"}


# ---- imports, lint, VBA --------------------------------------------------------
def test_scan_imports_and_pip_names():
    mods = engine.scan_imports("import os\nimport pandas as pd\nfrom PIL import Image\nfrom . import x\n")
    assert {"pandas", "PIL"} <= mods and "os" not in mods
    assert engine.pip_name("PIL") == "Pillow" and engine.pip_name("pandas") == "pandas"


def test_builtin_lint_finds_syntax_error():
    issues = engine.builtin_lint("def f(:\n    pass\n")
    assert issues and any("1" in str(i) or "2" in str(i) for i in issues)
    assert engine.builtin_lint("x = 1\nprint(x)\n") == [] or all("syntax" not in str(i).lower()
                                                               for i in engine.builtin_lint("x = 1\n"))


VBA_OK = '''Option Explicit
Public Sub CleanSheet()
    Dim i As Long
    For i = 1 To 10
        If i > 5 Then
            Debug.Print i
        End If
    Next i
End Sub
Private Sub Helper()
End Sub
Sub WithArgs(x As Long)
End Sub
'''


def test_vba_subs_and_check():
    assert engine.vba_subs(VBA_OK) == ["CleanSheet"]
    assert engine.check_vba(VBA_OK) == []
    broken = "Sub A()\n    If x Then\n        y = 1\nEnd Sub\n"
    issues = engine.check_vba(broken)
    assert any("closes a block" in i or "never closed" in i for i in issues)
    assert any("Option Explicit" in i for i in issues)


# ---- scheduling ----------------------------------------------------------------
def test_daily_schedule_due_window():
    now = datetime(2027, 1, 4, 9, 5)                       # a Monday
    s = {"enabled": 1, "kind": "daily", "at": "09:00", "created": "2027-01-01 08:00:00", "last_fire": None}
    assert engine.is_due(s, now)
    assert not engine.is_due(s, datetime(2027, 1, 4, 9, 30))          # more than 15 min late
    assert not engine.is_due({**s, "last_fire": "2027-01-04 09:00:30"}, now)
    assert not engine.is_due({**s, "enabled": 0}, now)


def test_weekly_and_interval_schedules():
    s = {"enabled": 1, "kind": "weekly", "at": "10:00", "weekdays": "2", "created": "2027-01-01 00:00:00"}
    nxt = engine.next_run(s, datetime(2027, 1, 4, 12, 0))             # Monday -> Wednesday
    assert nxt == datetime(2027, 1, 6, 10, 0)
    assert engine.describe_schedule(s) == "Wed at 10:00"
    i = {"enabled": 1, "kind": "interval", "interval_min": 30, "created": "2027-01-04 09:00:00", "last_fire": None}
    assert engine.is_due(i, datetime(2027, 1, 4, 9, 31))
    assert not engine.is_due(i, datetime(2027, 1, 4, 9, 10))
    assert engine.next_run(i, datetime(2027, 1, 4, 9, 10)) == datetime(2027, 1, 4, 9, 30)


# ---- helpers -------------------------------------------------------------------
def test_fmt_duration_and_fuzzy():
    assert util.fmt_duration(None) == "—"
    assert util.fmt_duration(0.25) == "250 ms"
    assert util.fmt_duration(3.21) == "3.2s"
    assert util.fmt_duration(125) == "2m 05s"
    assert util.fuzzy_score("mx", "merge_excel.py") is not None
    assert util.fuzzy_score("zzz", "merge_excel.py") is None
    assert util.fuzzy_score("merge", "merge_excel.py") > util.fuzzy_score("merge", "xx_m_e_r_g_e.py")


# ---- security ------------------------------------------------------------------
def test_password_hash_roundtrip():
    h, s = security.hash_password("secret pw", iterations=1000)
    assert security.verify_password(h, s, "secret pw", 1000)
    assert not security.verify_password(h, s, "Secret pw", 1000)


def test_save_and_check_password(tmp_path, monkeypatch):
    monkeypatch.setattr(security, "AUTH_FILE", tmp_path / "auth.json")
    monkeypatch.setattr(security, "PBKDF2_ITERATIONS", 1000)
    assert not security.check_password("x")                 # no password yet
    security.save_auth("hunter2")
    assert security.check_password("hunter2")
    assert not security.check_password("hunter3")


def test_legacy_hash_is_upgraded(tmp_path, monkeypatch):
    auth = tmp_path / "auth.json"
    monkeypatch.setattr(security, "AUTH_FILE", auth)
    monkeypatch.setattr(security, "LEGACY_ITERATIONS", 500)
    monkeypatch.setattr(security, "PBKDF2_ITERATIONS", 1000)
    h, s = security.hash_password("old", iterations=500)
    auth.write_text(f'{{"hash": "{h}", "salt": "{s}"}}', encoding="utf-8")   # v2.0 file: no iterations
    assert security.check_password("old")
    assert '"iterations": 1000' in auth.read_text(encoding="utf-8")


# ---- database + runner ---------------------------------------------------------
def make_result(script="a.py", status="success"):
    return RunResult(script, script, "python", status, 0, 1.5, "out", "", "2027-01-04 09:00:00",
                     [], ["--x", "1"], "cli")


def test_database_runs_and_params(tmp_path):
    db = Database(tmp_path / "t.db")
    rid = db.add_run(make_result())
    db.add_run(make_result("b.py", "failed"))
    assert db.get_run(rid)["script"] == "a.py"
    assert [r["script"] for r in db.list_runs()] == ["b.py", "a.py"]
    assert [r["script"] for r in db.list_runs(status="failed")] == ["b.py"]
    db.set_last_params("a.py", {"rows": "7"})
    assert db.get_last_params("a.py") == {"rows": "7"}
    db.clear_runs("a.py")
    assert [r["script"] for r in db.list_runs()] == ["b.py"]


def test_runner_executes_a_real_script(tmp_path, monkeypatch):
    monkeypatch.setitem(config.CFG.data, "workspace", str(tmp_path / "ws"))
    monkeypatch.setitem(config.CFG.data, "python_path", sys.executable)
    script = tmp_path / "ws" / "hello.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("import os, sys\nprint('hello', sys.argv[1:], os.environ.get('FP_PARAM_MONTH'))\n",
                      encoding="utf-8")
    events = []
    db = Database(tmp_path / "r.db")
    res = ScriptRunner(events.append, db).execute("hello.py", "hello.py", script, "python",
                                                  args=["--a", "1"], env_extra={"FP_PARAM_MONTH": "Feb"})
    assert res.status == "success" and res.exit_code == 0
    assert "hello ['--a', '1'] Feb" in res.stdout
    assert db.list_runs()[0]["script"] == "hello.py"
    assert events[-1][0] == "finished"


def test_runner_reports_failure_and_timeout(tmp_path, monkeypatch):
    monkeypatch.setitem(config.CFG.data, "workspace", str(tmp_path / "ws"))
    monkeypatch.setitem(config.CFG.data, "python_path", sys.executable)
    (tmp_path / "ws").mkdir(exist_ok=True)
    bad = tmp_path / "ws" / "bad.py"
    bad.write_text("raise SystemExit(3)\n", encoding="utf-8")
    slow = tmp_path / "ws" / "slow.py"
    slow.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    runner = ScriptRunner(lambda e: None, Database(tmp_path / "f.db"))
    res = runner.execute("bad.py", "bad.py", bad, "python")
    assert res.status == "failed" and res.exit_code == 3
    res = runner.execute("slow.py", "slow.py", slow, "python", timeout=1)
    assert res.status == "timeout"
