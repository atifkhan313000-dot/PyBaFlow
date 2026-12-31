"""Ask Claude: let the user's own Claude write or fix PyBaFlow scripts.

Two ways to connect, tried in this order:
  1. Claude Code installed on this PC (the `claude` command): uses the person's own
     Claude plan, no API key needed. PyBaFlow runs `claude -p "<prompt>"`.
  2. An Anthropic API key saved in the Secrets vault as ANTHROPIC_API_KEY.

What Claude writes is NEVER run automatically: PyBaFlow extracts the code, runs
Script Guard on it and opens it in the Script Builder, where the person reads,
saves and runs it themselves.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
DEFAULT_MODEL = "claude-sonnet-5-6"
KEY_NAME = "ANTHROPIC_API_KEY"

SYSTEM = """You write Python automation scripts for PyBaFlow, a Windows desktop app used by \
accountants and small businesses. Follow these rules exactly:
- Reply with ONE complete Python script in a single ```python code block, then at most 3 short \
lines explaining it. No other code blocks.
- Declare every input the user must choose as a header line at the very top:
  # @param <name>: <file|folder|str|int|float|bool> = <default> -- <short help>
  and read it with os.environ["FP_PARAM_<NAME IN CAPITALS>"].
- Write output files into os.environ["FP_OUTPUT_DIR"]. Never overwrite the input files unless asked.
- If the output is a table, add data checks as header lines, e.g. "# @check unique Invoice No", \
"# @check not_blank Amount", "# @check balanced Debit = Credit".
- Never put passwords or API keys in the code. If one is needed, add "# @secret NAME" and read \
os.environ["NAME"].
- Use only the standard library, pandas and openpyxl unless the task truly needs more.
- No network access, no shell commands, no deleting files unless the user explicitly asks.
- Print a short summary at the end (rows read, rows written, file names)."""

CODE_RE = re.compile(r"```(?:python|py)?[ \t]*\r?\n(.*?)```", re.S | re.I)


class ClaudeError(Exception):
    pass


def find_cli() -> str | None:
    """Path of the Claude Code command, if installed."""
    for name in ("claude", "claude.cmd", "claude.exe"):
        p = shutil.which(name)
        if p:
            return p
    return None


def detect(vault=None) -> tuple:
    """('cli', path) | ('api', None) | (None, reason)."""
    cli = find_cli()
    if cli:
        return "cli", cli
    if vault is not None:
        try:
            if vault.unlocked and KEY_NAME in vault.names():
                return "api", None
        except Exception:  # noqa: BLE001
            pass
    return None, ("Install Claude Code (it uses your Claude plan), or save an Anthropic API key in "
                  f"Settings > Secrets vault as {KEY_NAME}.")


def build_prompt(task: str, existing_code: str | None = None, error: str | None = None) -> str:
    task = task.strip()
    if not task:
        raise ClaudeError("Tell Claude what the script should do.")
    parts = [f"Task: {task}"]
    if existing_code:
        parts.append("Change this existing PyBaFlow script (keep its @param lines unless the task says "
                     "otherwise):\n```python\n" + existing_code[:60000] + "\n```")
    if error:
        parts.append("Its last run failed with this error, fix it:\n```\n" + error[-6000:] + "\n```")
    return "\n\n".join(parts)


def extract_code(text: str) -> str:
    """The first Python code block of Claude's answer (or the whole answer if it is plain code)."""
    m = CODE_RE.search(text or "")
    if m:
        return m.group(1).strip() + "\n"
    stripped = (text or "").strip()
    if stripped.startswith(("import ", "from ", "# @param", "#!")):
        return stripped + "\n"
    raise ClaudeError("Claude's answer had no Python code block.")


def ask_cli(prompt: str, cli: str | None = None, timeout: int = 240) -> str:
    cli = cli or find_cli()
    if not cli:
        raise ClaudeError("Claude Code is not installed.")
    full = SYSTEM + "\n\n" + prompt
    flags = {"creationflags": 0x08000000} if os.name == "nt" else {}
    try:
        # the prompt goes in on stdin: Windows' claude.cmd would mangle a long, multi-line argument
        proc = subprocess.run([cli, "-p", "Follow the instructions given on standard input."], input=full,
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, **flags)
    except subprocess.TimeoutExpired as exc:
        raise ClaudeError(f"Claude did not answer within {timeout} s.") from exc
    except OSError as exc:
        raise ClaudeError(f"Could not start Claude Code: {exc}") from exc
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "").strip()[-400:]
        if "login" in msg.lower() or "auth" in msg.lower():
            msg += "\nOpen a terminal, run `claude` once and sign in, then try again."
        raise ClaudeError(f"Claude Code stopped with an error: {msg}")
    return proc.stdout


def ask_api(prompt: str, api_key: str, model: str = DEFAULT_MODEL, timeout: int = 180, opener=None) -> str:
    body = json.dumps({"model": model, "max_tokens": 8000, "system": SYSTEM,
                       "messages": [{"role": "user", "content": prompt}]}).encode("utf-8")
    req = urllib.request.Request(API_URL, data=body, method="POST", headers={
        "x-api-key": api_key, "anthropic-version": API_VERSION, "content-type": "application/json"})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300] if hasattr(exc, "read") else ""
        hint = {401: "The API key is wrong or expired.", 429: "Too many requests or no credit left.",
                404: "That model name isn't available to this key."}.get(exc.code, "")
        raise ClaudeError(f"Anthropic API error {exc.code}. {hint} {detail}".strip()) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ClaudeError(f"Could not reach the Anthropic API: {exc}") from exc
    texts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
    if not texts:
        raise ClaudeError("The API answered without any text.")
    return "\n".join(texts)


def write_script(task: str, existing_code: str | None = None, error: str | None = None, vault=None,
                 model: str = DEFAULT_MODEL) -> dict:
    """Ask the user's Claude for a script. Returns {code, answer, via, guard} (guard = Script Guard report)."""
    from .guard import scan_python
    via, info = detect(vault)
    prompt = build_prompt(task, existing_code, error)
    if via == "cli":
        answer = ask_cli(prompt, info)
    elif via == "api":
        answer = ask_api(prompt, vault.get(KEY_NAME), model)
    else:
        raise ClaudeError(info)
    code = extract_code(answer)
    return {"code": code, "answer": answer, "via": via, "guard": scan_python(code)}
