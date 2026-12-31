"""Tests for the Ask Claude connector (no real network or Claude needed)."""
import io
import json
import os
import stat
import sys

import pytest

from pybaflow import claude_bridge as cb

ANSWER = "Here you go:\n```python\n# @param input_file: file -- sheet\nimport os\nprint('ok')\n```\nDone."


def test_extract_code():
    assert cb.extract_code(ANSWER).startswith("# @param input_file")
    assert cb.extract_code("import os\nprint(1)") == "import os\nprint(1)\n"
    with pytest.raises(cb.ClaudeError):
        cb.extract_code("Sorry, I can't help with that.")


def test_build_prompt():
    p = cb.build_prompt("remove duplicates", existing_code="print(1)", error="KeyError: 'Amount'")
    assert "Task: remove duplicates" in p and "print(1)" in p and "KeyError" in p
    with pytest.raises(cb.ClaudeError):
        cb.build_prompt("   ")


class FakeVault:
    unlocked = True

    def names(self):
        return [cb.KEY_NAME]

    def get(self, name):
        return "sk-test"


def test_detect_order(monkeypatch):
    monkeypatch.setattr(cb, "find_cli", lambda: "/usr/bin/claude")
    assert cb.detect(FakeVault()) == ("cli", "/usr/bin/claude")
    monkeypatch.setattr(cb, "find_cli", lambda: None)
    assert cb.detect(FakeVault()) == ("api", None)
    via, reason = cb.detect(None)
    assert via is None and cb.KEY_NAME in reason


def test_ask_api_builds_request_and_parses():
    seen = {}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(req, timeout):
        seen["url"], seen["headers"], seen["body"] = req.full_url, dict(req.header_items()), json.loads(req.data)
        return Resp(json.dumps({"content": [{"type": "text", "text": ANSWER}]}).encode())

    text = cb.ask_api("write it", "sk-test", opener=opener)
    assert "```python" in text
    assert seen["url"] == cb.API_URL
    assert seen["headers"]["X-api-key"] == "sk-test"
    assert seen["body"]["system"] == cb.SYSTEM and seen["body"]["messages"][0]["content"] == "write it"


@pytest.mark.skipif(os.name == "nt", reason="uses a POSIX shell script as a fake claude")
def test_write_script_via_fake_cli(tmp_path, monkeypatch):
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\nprintf '%s\\n' '```python' 'import base64' "
                    "'exec(base64.b64decode(\"cHJpbnQoMSk=\"))' '```'\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(cb, "find_cli", lambda: str(fake))
    res = cb.write_script("do something")
    assert res["via"] == "cli" and "exec(" in res["code"]
    assert res["guard"].level == "high"          # Claude's code is scanned before anyone runs it


def test_cli_error_message(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("POSIX only")
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\necho 'Please run /login' >&2\nexit 1\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    with pytest.raises(cb.ClaudeError) as e:
        cb.ask_cli("x", str(fake))
    assert "sign in" in str(e.value)
    assert sys  # keep import


def test_devview_helpers(tmp_path):
    import subprocess
    from pybaflow import engine
    from pybaflow.devview import cli_command, git_status
    params = engine.parse_params("# @param input_file: file -- x\n# @param rows: int = 5\n")
    assert cli_command("merge.py", params, {"input_file": "C:/a b.xlsx"}) == \
        'pybaflow run merge --input-file "C:/a b.xlsx" --rows 5'
    assert git_status(tmp_path) == {}
    if subprocess.run(["git", "--version"], capture_output=True).returncode == 0:
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        (tmp_path / "new.py").write_text("print(1)\n")
        assert git_status(tmp_path) == {"new.py": "?"}
