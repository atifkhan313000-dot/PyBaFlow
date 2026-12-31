"""Tests for the command line:  python -m pybaflow run <script> --param value"""
import sys

import pytest

from pybaflow import cli, config


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setitem(config.CFG.data, "workspace", str(ws))
    monkeypatch.setitem(config.CFG.data, "python_path", sys.executable)
    monkeypatch.setattr(cli, "DB_FILE", tmp_path / "cli.db")
    (ws / "greet.py").write_text(
        "import argparse\n"
        "ap = argparse.ArgumentParser()\n"
        "ap.add_argument('--name', required=True)\n"
        "ap.add_argument('--times', type=int, default=1)\n"
        "ap.add_argument('--shout', action='store_true')\n"
        "a = ap.parse_args()\n"
        "msg = f'hi {a.name}'\n"
        "print((msg.upper() if a.shout else msg + '|') * a.times)\n", encoding="utf-8")
    (ws / "env_param.py").write_text(
        "# @param month = Jan -- report month\nimport os\nprint('month=' + os.environ['FP_PARAM_MONTH'])\n",
        encoding="utf-8")
    (ws / "_private.py").write_text("print('hidden')\n", encoding="utf-8")
    (ws / "macro.bas").write_text("Sub A()\nEnd Sub\n", encoding="utf-8")
    return ws


def test_parse_param_args():
    assert cli.parse_param_args(["--a", "1", "--flag", "--b=x y", "--report-month", "Feb"]) == \
        {"a": "1", "flag": "true", "b": "x y", "report_month": "Feb"}
    with pytest.raises(SystemExit):
        cli.parse_param_args(["stray"])


def test_list_hides_private_scripts(workspace, capsys):
    assert cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "greet.py" in out and "macro.bas" in out and "_private.py" not in out


def test_resolve_script_by_stem_and_path(workspace):
    assert cli.resolve_script("greet").name == "greet.py"
    assert cli.resolve_script("GREET").name == "greet.py"
    assert cli.resolve_script(str(workspace / "env_param.py")).name == "env_param.py"
    assert cli.resolve_script("nope") is None


def test_run_with_params(workspace, capsys):
    assert cli.main(["run", "greet", "--name", "Atif", "--times", "2"]) == 0
    assert "hi Atif|hi Atif|" in capsys.readouterr().out
    assert cli.main(["run", "greet.py", "--name=QN", "--shout", "--quiet"]) == 0
    out = capsys.readouterr().out
    assert "greet.py: success" in out and "HI QN" not in out      # --quiet hides the script output


def test_run_header_params_and_defaults(workspace, capsys):
    assert cli.main(["run", "env_param"]) == 0
    assert "month=Jan" in capsys.readouterr().out
    assert cli.main(["run", "env_param", "--month", "Mar"]) == 0
    assert "month=Mar" in capsys.readouterr().out


def test_run_rejects_bad_input(workspace, capsys):
    assert cli.main(["run", "greet"]) == 2                       # --name is required
    assert "Missing required" in capsys.readouterr().err
    assert cli.main(["run", "greet", "--name", "x", "--colour", "red"]) == 2
    assert "Unknown parameter" in capsys.readouterr().err
    assert cli.main(["run", "missing_script"]) == 2
    (workspace / "needs_file.py").write_text("# @param input_file: file -- the file\nprint(1)\n", encoding="utf-8")
    assert cli.main(["run", "needs_file"]) == 2                  # header file params need a value


def test_failed_script_returns_its_exit_code(workspace):
    (workspace / "boom.py").write_text("raise SystemExit(4)\n", encoding="utf-8")
    assert cli.main(["run", "boom", "--quiet"]) == 4


def test_params_and_history(workspace, capsys):
    assert cli.main(["params", "greet"]) == 0
    out = capsys.readouterr().out
    assert "--name" in out and "required" in out and "default 1" in out
    cli.main(["run", "env_param", "--quiet"])
    capsys.readouterr()
    assert cli.main(["history", "-n", "5"]) == 0
    assert "env_param.py" in capsys.readouterr().out


def test_version(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert config.APP_VERSION in capsys.readouterr().out
