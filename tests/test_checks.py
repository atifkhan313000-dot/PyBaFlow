"""Tests for output data-quality checks (# @check lines)."""
import sys

import pandas as pd
import pytest

from pybaflow import checks, config
from pybaflow.database import Database
from pybaflow.engine import ScriptRunner

DF = pd.DataFrame({"Date": ["05/01/2027", "15/01/2027", "02/02/2027"], "Invoice No ": ["A1", "A1", None],
                   "Debit": ["1,000.00", 500, 0], "Credit": [0, 0, "(1,500)"], "Amount": ["AED 10", -5, 3]})


def test_parse_checks():
    code = "# @check unique Invoice No\n#@check rows >= 1\nprint(1)\n# not a check\n"
    assert checks.parse_checks(code) == [("unique", "Invoice No"), ("rows", ">= 1")]


@pytest.mark.parametrize("kind,arg,ok,rows", [
    ("not_blank", "Invoice No", False, [4]),
    ("unique", "invoice no", False, [2, 3]),
    ("positive", "Amount", False, [3]),
    ("rows", ">= 1", True, []),
    ("rows", "= 5", False, []),
    ("columns", "Date, Debit", True, []),
    ("columns", "Date, VAT", False, []),
    ("in_period", "Date 2027-01-01..2027-01-31", False, [4]),
    ("sum", "Debit = 1500", True, []),
    ("bogus", "x", False, []),
])
def test_run_check(kind, arg, ok, rows):
    r = checks.run_check(DF, kind, arg)
    assert r.ok is ok, str(r)
    assert r.rows == rows


def test_balanced_handles_brackets_and_commas():
    r = checks.run_check(DF, "balanced", "Debit = Credit")
    assert not r.ok and "difference 3,000.00" in r.message      # (1,500) is negative 1500


def test_runner_marks_warning_when_check_fails(tmp_path, monkeypatch):
    monkeypatch.setitem(config.CFG.data, "workspace", str(tmp_path / "ws"))
    monkeypatch.setitem(config.CFG.data, "python_path", sys.executable)
    (tmp_path / "ws").mkdir()
    s = tmp_path / "ws" / "rep.py"
    s.write_text("# @check unique ID\nimport os, pandas as pd\n"
                 "pd.DataFrame({'ID': [1, 1]}).to_csv(os.path.join(os.environ['FP_OUTPUT_DIR'], 'r.csv'), index=False)\n",
                 encoding="utf-8")
    res = ScriptRunner(lambda e: None, Database(tmp_path / "c.db")).execute("rep.py", "rep.py", s, "python")
    assert res.status == "warning"
    s.write_text(s.read_text().replace("[1, 1]", "[1, 2]"), encoding="utf-8")
    res = ScriptRunner(lambda e: None, Database(tmp_path / "c.db")).execute("rep.py", "rep.py", s, "python")
    assert res.status == "success"
