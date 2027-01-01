"""Tests for `pybaflow doctor` (read-only health check)."""
import json
import sqlite3
import sys

from pybaflow import cli, config, doctor


class Cfg:
    def __init__(self, **data):
        self.data = data


def test_every_check_runs_and_json_is_valid(capsys):
    code = cli.main(["doctor", "--json"])
    rows = json.loads(capsys.readouterr().out)
    assert {"name", "level", "message", "fix"} <= set(rows[0])
    assert all(r["level"] in doctor.LEVELS for r in rows)
    assert code == max(doctor.LEVELS[r["level"]] for r in rows)


def test_a_crashing_check_does_not_stop_the_rest():
    def boom():
        raise RuntimeError("nope")
    res = doctor.run_all([boom, doctor.check_python])
    assert res[0].level == "warn" and "nope" in res[0].message
    assert res[1].name == "App Python"


def test_script_python_missing_is_a_problem():
    r = doctor.check_script_python(Cfg(python_path="/no/such/python.exe"))
    assert r.level == "bad" and "Settings" in r.fix


def test_script_python_default_is_the_app_python():
    r = doctor.check_script_python(Cfg(python_path=""))
    assert r.level == "ok" and "same as the app" in r.message
    assert doctor.check_script_python(Cfg(python_path=sys.executable)).level == "ok"


def test_workspace_counts_scripts_and_leaves_no_probe(tmp_path):
    (tmp_path / "a.py").write_text("print(1)")
    (tmp_path / "m.bas").write_text("Sub A()\nEnd Sub")
    (tmp_path / "_hidden.py").write_text("")
    res = doctor.check_workspace(Cfg(workspace=str(tmp_path)))
    assert res[0].level == "ok" and "2 scripts" in res[0].message
    assert sorted(p.name for p in tmp_path.iterdir()) == ["_hidden.py", "a.py", "m.bas"]


def test_missing_workspace_is_a_warning(tmp_path):
    assert doctor.check_workspace(Cfg(workspace=str(tmp_path / "nope")))[0].level == "warn"


def test_database_healthy_and_damaged(tmp_path):
    db = tmp_path / "engine.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE runs (id INTEGER)")
    con.execute("INSERT INTO runs VALUES (1)")
    con.commit()
    con.close()
    r = doctor.check_database(db)
    assert r.level == "ok" and "1 runs" in r.message
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"this is not a database" * 100)
    assert doctor.check_database(bad).level == "bad"
    assert doctor.check_database(tmp_path / "none.db").level == "info"


def test_damaged_settings_file(monkeypatch, tmp_path):
    f = tmp_path / "config.json"
    f.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_FILE", f)
    assert doctor.check_settings().level == "bad"
    f.write_text("{}", encoding="utf-8")
    assert doctor.check_settings().level == "ok"


def test_report_text():
    res = [doctor.Check("A", "ok", "fine"), doctor.Check("B", "warn", "hmm", "do this")]
    text = doctor.report(res)
    assert "[WARN] B: hmm" in text and "fix: do this" in text and "1 warning" in text
    assert doctor.exit_code(res) == 1
    assert doctor.exit_code([doctor.Check("A", "info", "x")]) == 0
