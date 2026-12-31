"""Script analysis, execution engine, scheduling and achievements (no UI)."""
from __future__ import annotations

import ast
import bisect
import difflib
import fnmatch
import hashlib
import hmac
import importlib
import importlib.metadata
import importlib.util
import json
import os
import queue
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from .config import *  # noqa: F401,F403
from .util import *  # noqa: F401,F403
from .security import *  # noqa: F401,F403
from .database import *  # noqa: F401,F403

# =============================================================================
#  SCRIPT ANALYSIS  (parameters, imports, lint, format, VBA, outputs, pip)
# =============================================================================
def get_python() -> str:
    """Interpreter used to run user scripts (safe when packaged with PyInstaller)."""
    custom = str(CFG["python_path"]).strip()
    if custom and Path(custom).exists():
        return custom
    if getattr(sys, "frozen", False):
        return shutil.which("python") or shutil.which("py") or "python"
    return sys.executable


def own_interpreter() -> bool:
    return get_python() == sys.executable


@dataclass
class Param:
    name: str
    type: str = "str"
    default: str = ""
    help: str = ""
    source: str = "header"          # "header" (env var) or "argparse" (command line)
    flag: str | None = None
    required: bool = False
    choices: list | None = None
    action: str = ""


HEADER_PARAM_RE = re.compile(
    r"^\s*#\s*@param\s+(?P<name>\w+)(?:\s*:\s*(?P<type>\w+))?"
    r"(?:\s*=\s*(?P<default>.*?))?(?:\s+--\s*(?P<help>.*))?\s*$")


def _literal(node):
    if node is None:
        return None
    try:
        return ast.literal_eval(node)
    except Exception:  # noqa: BLE001
        return None


def parse_params(code: str) -> list:
    """Detect runtime parameters: argparse.add_argument(...) calls and '# @param' header lines."""
    params: list[Param] = []
    try:
        tree = ast.parse(code)
    except SyntaxError:
        tree = None
    if tree is not None:
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "add_argument"):
                continue
            strs = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if not strs or "-h" in strs or "--help" in strs:
                continue
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            longs = [s for s in strs if s.startswith("--")]
            shorts = [s for s in strs if s.startswith("-") and not s.startswith("--")]
            if longs:
                flag, name = longs[0], longs[0].lstrip("-").replace("-", "_")
            elif shorts:
                flag, name = shorts[0], shorts[0].lstrip("-")
            else:
                flag, name = None, strs[0]
            action = _literal(kw.get("action")) or ""
            ptype = "str"
            t = kw.get("type")
            if isinstance(t, ast.Name) and t.id in ("int", "float"):
                ptype = t.id
            if action in ("store_true", "store_false"):
                ptype = "bool"
            lname = name.lower()
            if ptype == "str":
                if any(k in lname for k in ("dir", "folder")):
                    ptype = "folder"
                elif any(k in lname for k in ("file", "input", "workbook", "excel", "path")):
                    ptype = "file"
            default = _literal(kw.get("default"))
            choices = _literal(kw.get("choices"))
            params.append(Param(
                name=name, type=ptype, default="" if default is None else str(default),
                help=_literal(kw.get("help")) or "", source="argparse", flag=flag,
                required=bool(_literal(kw.get("required"))) or flag is None,
                choices=list(choices) if isinstance(choices, (list, tuple)) else None, action=action))
    seen = {p.name for p in params}
    for line in code.splitlines()[:80]:
        m = HEADER_PARAM_RE.match(line)
        if m and m.group("name") not in seen:
            ptype = (m.group("type") or "str").lower()
            if ptype not in ("str", "int", "float", "bool", "file", "folder"):
                ptype = "str"
            params.append(Param(name=m.group("name"), type=ptype,
                                default=(m.group("default") or "").strip().strip("\"'"),
                                help=(m.group("help") or "").strip(), source="header"))
            seen.add(m.group("name"))
    return params


def build_cli(params: list, values: dict) -> list:
    positional, args = [], []
    for p in params:
        if p.source != "argparse":
            continue
        v = values.get(p.name, p.default)
        if p.type == "bool":
            truthy = str(v).lower() in ("1", "true", "yes", "on")
            if p.flag and ((p.action == "store_true" and truthy) or (p.action == "store_false" and not truthy)):
                args.append(p.flag)
            continue
        if v in (None, ""):
            continue
        if p.flag:
            args += [p.flag, str(v)]
        else:
            positional.append(str(v))
    return positional + args


def build_param_env(params: list, values: dict) -> dict:
    env = {}
    for p in params:
        if p.source == "header":
            env[f"FP_PARAM_{p.name.upper()}"] = str(values.get(p.name, p.default))
    return env


# ---- imports & dependencies -------------------------------------------------
_FALLBACK_STDLIB = {
    "os", "sys", "re", "json", "math", "time", "datetime", "pathlib", "csv", "shutil", "subprocess",
    "threading", "collections", "itertools", "functools", "typing", "logging", "argparse", "random",
    "sqlite3", "tempfile", "glob", "io", "copy", "string", "statistics", "decimal", "fractions",
    "zipfile", "hashlib", "urllib", "http", "email", "smtplib", "tkinter", "unittest", "dataclasses",
    "enum", "abc", "contextlib", "traceback", "warnings", "queue", "socket", "ssl", "struct", "uuid",
    "calendar", "textwrap", "pprint", "operator", "heapq", "bisect", "base64", "getpass", "platform",
    "ast", "inspect", "importlib", "configparser", "xml", "html", "asyncio", "concurrent", "multiprocessing",
}
STDLIB = set(getattr(sys, "stdlib_module_names", _FALLBACK_STDLIB)) | {"__future__"}

IMPORT_TO_PIP = {
    "cv2": "opencv-python", "PIL": "Pillow", "yaml": "PyYAML", "sklearn": "scikit-learn",
    "win32com": "pywin32", "win32api": "pywin32", "win32con": "pywin32", "win32gui": "pywin32",
    "pythoncom": "pywin32", "pywintypes": "pywin32", "bs4": "beautifulsoup4", "dateutil": "python-dateutil",
    "docx": "python-docx", "pptx": "python-pptx", "fitz": "PyMuPDF", "serial": "pyserial",
    "dotenv": "python-dotenv", "xlsxwriter": "XlsxWriter", "attr": "attrs", "Crypto": "pycryptodome",
    "jwt": "PyJWT", "skimage": "scikit-image", "git": "GitPython", "PyPDF2": "PyPDF2", "pypdf": "pypdf",
    "customtkinter": "customtkinter", "tkinterdnd2": "tkinterdnd2", "xlwings": "xlwings",
}


def scan_imports(code: str, local_dir: Path | None = None) -> set:
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return set()
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            mods.add(n.module.split(".")[0])
    mods -= STDLIB
    if local_dir:
        mods = {m for m in mods if not ((local_dir / f"{m}.py").exists() or (local_dir / m).is_dir())}
    return mods


def pip_name(module: str) -> str:
    return IMPORT_TO_PIP.get(module, module)


def check_modules(mods) -> dict:
    """{module: installed?}  Checked in the interpreter that will actually run the scripts."""
    mods = sorted(set(mods))
    if not mods:
        return {}
    if own_interpreter():
        out = {}
        for m in mods:
            try:
                out[m] = importlib.util.find_spec(m) is not None
            except Exception:  # noqa: BLE001
                out[m] = False
        return out
    code = ("import importlib.util,json,sys;"
            "print(json.dumps({m: importlib.util.find_spec(m) is not None for m in sys.argv[1:]}))")
    try:
        p = subprocess.run([get_python(), "-c", code, *mods], capture_output=True, text=True,
                           timeout=30, creationflags=NO_WINDOW)
        return json.loads(p.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return {m: False for m in mods}


def package_version(dist: str):
    try:
        return importlib.metadata.version(dist)
    except Exception:  # noqa: BLE001
        return None


def pip_install(packages: list, emit_line) -> int:
    """Blocking pip install that streams output through emit_line(str). Run in a thread."""
    cmd = [get_python(), "-m", "pip", "install", "--disable-pip-version-check", *packages]
    emit_line("$ " + " ".join(cmd) + "\n")
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        for line in proc.stdout:
            emit_line(line)
        return proc.wait()
    except Exception as exc:  # noqa: BLE001
        emit_line(f"pip failed to start: {exc}\n")
        return 1


# ---- lint / format ----------------------------------------------------------
def _run_tool(args: list, stdin: str, timeout: int = 40):
    return subprocess.run([get_python(), *args], input=stdin, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout, creationflags=NO_WINDOW)


def builtin_lint(code: str) -> list:
    issues = []
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"{e.lineno}:{e.offset or 0}: SyntaxError: {e.msg}"]
    imported = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                imported[(a.asname or a.name).split(".")[0]] = n.lineno
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                if a.name != "*":
                    imported[a.asname or a.name] = n.lineno
        elif isinstance(n, ast.ExceptHandler) and n.type is None:
            issues.append(f"{n.lineno}:1: bare 'except:' hides errors - catch Exception instead")
        elif isinstance(n, ast.Compare):
            for op, comp in zip(n.ops, n.comparators):
                if isinstance(op, (ast.Eq, ast.NotEq)) and isinstance(comp, ast.Constant) and comp.value is None:
                    issues.append(f"{n.lineno}:1: comparison to None should use 'is' / 'is not'")
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in n.args.defaults:
                if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                    issues.append(f"{n.lineno}:1: mutable default argument in '{n.name}'")
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    used |= {n.value.id for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
    for name, line in sorted(imported.items(), key=lambda kv: kv[1]):
        if name not in used:
            issues.append(f"{line}:1: '{name}' imported but unused")
    return issues


def run_lint(code: str):
    """Returns (tool_name, [issue lines]). Prefers ruff, then pyflakes, then a built-in checker."""
    attempts = [
        ("ruff", ["-m", "ruff", "check", "--stdin-filename", "script.py", "--output-format", "concise", "-"]),
        ("pyflakes", ["-m", "pyflakes"]),
    ]
    for tool, args in attempts:
        try:
            p = _run_tool(args, code)
        except Exception:  # noqa: BLE001
            continue
        if "No module named" in (p.stderr or ""):
            continue
        lines = (p.stdout + "\n" + p.stderr).strip().splitlines()
        issues = [ln for ln in lines if ln.strip()
                  and not ln.startswith(("All checks passed", "Found ", "warning:"))]
        return tool, issues
    return "built-in checker", builtin_lint(code)


def format_code(code: str):
    """Returns (tool_name, formatted_code). Raises RuntimeError when no formatter is installed."""
    for tool, args in (("black", ["-m", "black", "-q", "-"]),
                       ("ruff format", ["-m", "ruff", "format", "--stdin-filename", "script.py", "-"])):
        try:
            p = _run_tool(args, code)
        except Exception:  # noqa: BLE001
            continue
        if "No module named" in (p.stderr or ""):
            continue
        if p.returncode != 0:
            raise RuntimeError((p.stderr or "formatter failed").strip()[:400])
        return tool, p.stdout
    raise RuntimeError("No formatter found. Install one from Env Health Check (black or ruff).")


# ---- VBA helpers ------------------------------------------------------------
VBA_SUB_RE = re.compile(r"^\s*(?P<vis>Public\s+|Private\s+|Friend\s+)?Sub\s+(?P<name>[A-Za-z_]\w*)\s*\((?P<args>[^)]*)\)",
                        re.I | re.M)


def vba_subs(code: str) -> list:
    """Public, parameter-less Subs - the ones Excel can run directly."""
    out = []
    for m in VBA_SUB_RE.finditer(code):
        if (m.group("vis") or "").strip().lower() == "private":
            continue
        if m.group("args").strip():
            continue
        out.append(m.group("name"))
    return out


_VBA_OPEN = [("Sub", r"^\s*(?:(?:Public|Private|Friend|Static)\s+)*Sub\b", r"^\s*End\s+Sub\b"),
             ("Function", r"^\s*(?:(?:Public|Private|Friend|Static)\s+)*Function\b", r"^\s*End\s+Function\b"),
             ("If", r"^\s*If\b.*\bThen\s*$", r"^\s*End\s+If\b"),
             ("For", r"^\s*For\b", r"^\s*Next\b"),
             ("Do", r"^\s*Do\b", r"^\s*Loop\b"),
             ("While", r"^\s*While\b", r"^\s*Wend\b"),
             ("Select", r"^\s*Select\s+Case\b", r"^\s*End\s+Select\b"),
             ("With", r"^\s*With\b", r"^\s*End\s+With\b")]


def check_vba(code: str) -> list:
    """Lightweight structural check (block pairing). Real compilation only happens inside Excel."""
    issues, stack = [], []
    for no, raw in enumerate(code.splitlines(), 1):
        line = re.sub(r'"(?:""|[^"\n])*"', '""', raw)
        line = re.sub(r"'.*$", "", line)
        line = re.sub(r"^\s*Rem\b.*$", "", line, flags=re.I)
        if not line.strip():
            continue
        closed = False
        for kind, _op, cl in _VBA_OPEN:
            if re.match(cl, line, re.I):
                closed = True
                if stack and stack[-1][0] == kind:
                    stack.pop()
                else:
                    issues.append(f"{no}: '{line.strip()}' closes a block that is not open")
                break
        if closed:
            continue
        for kind, op, _cl in _VBA_OPEN:
            if re.match(op, line, re.I):
                stack.append((kind, no))
                break
    for kind, no in stack:
        issues.append(f"{no}: '{kind}' block is never closed")
    if not vba_subs(code):
        issues.append("0: no public parameter-less Sub found - nothing for Excel to run")
    if not re.search(r"^\s*Option\s+Explicit", code, re.I | re.M):
        issues.append("1: tip - add 'Option Explicit' at the top to catch typos in variable names")
    return issues


# ---- output-file detection (feeds the preview panel) ------------------------
OUTPUT_EXTS = {".xlsx", ".xlsm", ".xls", ".csv"}
_PATH_RE = re.compile(r"""[A-Za-z]:\\[^\r\n"'<>|*?]+?\.(?:xlsx|xlsm|xls|csv)|/[^\s"'<>|*?]+\.(?:xlsx|xlsm|xls|csv)""", re.I)


def _scan_dir(folder: Path, depth: int, acc: dict) -> None:
    try:
        with os.scandir(folder) as it:
            for e in it:
                if e.name.startswith(("~$", ".")):
                    continue
                if e.is_file() and Path(e.name).suffix.lower() in OUTPUT_EXTS:
                    acc[e.path] = e.stat().st_mtime
                elif e.is_dir() and depth > 0 and not e.name.startswith("_"):
                    _scan_dir(Path(e.path), depth - 1, acc)
    except OSError:
        pass


def snapshot_outputs() -> dict:
    acc: dict = {}
    _scan_dir(workspace_dir(), 0, acc)
    _scan_dir(output_dir(), 2, acc)
    return acc


def detect_outputs(before: dict, text: str, started_ts: float) -> list:
    after = snapshot_outputs()
    found = [p for p, m in after.items() if p not in before or m > before[p]]
    for m in _PATH_RE.finditer(text or ""):
        p = m.group(0).strip()
        try:
            if os.path.exists(p) and os.path.getmtime(p) >= started_ts - 2 and p not in found:
                found.append(p)
        except OSError:
            pass
    return found[:12]


# =============================================================================
#  EXECUTION ENGINE  (no UI code in here - everything talks through emit())
# =============================================================================
@dataclass
class RunResult:
    key: str
    script: str
    kind: str
    status: str
    exit_code: int | None
    duration: float
    stdout: str
    stderr: str
    started: str
    outputs: list = field(default_factory=list)
    args: list = field(default_factory=list)
    source: str = "manual"
    message: str = ""


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                           creationflags=NO_WINDOW)
        else:
            proc.kill()
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


class ScriptRunner:
    """Runs scripts/macros on worker threads and streams output as events.

    Events pushed through emit():
        ("status",   key, status)
        ("log",      key, text, tag)
        ("finished", key, RunResult)
    """

    def __init__(self, emit, db: Database):
        self.emit = emit
        self.db = db
        self._lock = threading.Lock()
        self.active: set = set()
        self.procs: dict = {}
        self.flags: dict = {}

    def is_running(self, key: str) -> bool:
        return key in self.active

    def running_keys(self) -> list:
        return list(self.active)

    # ---- control ------------------------------------------------------------
    def stop(self, key: str) -> bool:
        proc = self.procs.get(key)
        if proc and proc.poll() is None:
            self.flags[key] = "stopped"
            _kill_tree(proc)
            return True
        return False

    def stop_all(self) -> None:
        for k in list(self.procs):
            self.stop(k)

    def _timeout_kill(self, key: str) -> None:
        proc = self.procs.get(key)
        if proc and proc.poll() is None:
            self.flags[key] = "timeout"
            _kill_tree(proc)

    def _log(self, key: str, text: str, tag: str = "info") -> None:
        self.emit(("log", key, text, tag))

    # ---- main entry ---------------------------------------------------------
    def execute(self, key: str, script: str, path: Path, kind: str, args=None, env_extra=None,
                timeout: int = 0, source: str = "manual") -> RunResult | None:
        args = list(args or [])
        with self._lock:
            if key in self.active:
                return None
            self.active.add(key)
            self.flags.pop(key, None)
        started_dt = datetime.now()
        t0 = time.monotonic()
        before = snapshot_outputs()
        self.emit(("status", key, "running"))
        stamp = started_dt.strftime("%H:%M:%S")
        self._log(key, f"\n[{stamp}] ▶ EXECUTING {kind.upper()}: {script}"
                       + (f"  args: {' '.join(args)}" if args else "") + "\n" + "─" * 60 + "\n")
        try:
            if kind == "vba":
                status, code, out, err = self._run_vba(key, path)
            else:
                status, code, out, err = self._run_python(key, path, args, env_extra or {}, timeout)
        except Exception as exc:  # noqa: BLE001
            status, code, out, err = "failed", -1, "", f"{type(exc).__name__}: {exc}\n"
            self._log(key, err, "error")
        finally:
            with self._lock:
                self.active.discard(key)
                self.procs.pop(key, None)
        duration = time.monotonic() - t0
        outputs = detect_outputs(before, out + "\n" + err, started_dt.timestamp())
        res = RunResult(key, script, kind, status, code, duration, out, err,
                        started_dt.isoformat(sep=" ", timespec="seconds"), outputs, args, source)
        if key != SANDBOX_KEY:
            try:
                self.db.add_run(res)
            except Exception as exc:  # noqa: BLE001
                self._log(key, f"[history] could not save run: {exc}\n", "warning")
        verdict = {"success": "✅ finished OK", "failed": "❌ failed", "stopped": "⏹ stopped by user",
                   "timeout": "⌛ killed - timeout reached"}.get(status, status)
        self._log(key, "─" * 60 + f"\n[{datetime.now():%H:%M:%S}] {verdict}  "
                       f"(exit {code}, {fmt_duration(duration)})\n",
                  "success" if status == "success" else "error" if status in ("failed", "timeout") else "warning")
        if outputs:
            self._log(key, "📊 Output files: " + "; ".join(Path(o).name for o in outputs) + "\n", "info")
        self.emit(("status", key, status))
        self.emit(("finished", key, res))
        return res

    # ---- python -------------------------------------------------------------
    def _run_python(self, key, path, args, env_extra, timeout):
        env = os.environ.copy()
        env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1",
                    "FP_WORKSPACE": str(workspace_dir()), "FP_OUTPUT_DIR": str(output_dir())})
        env.update(env_extra)
        cmd = [get_python(), "-u", str(path), *args]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace", cwd=str(workspace_dir()),
                                env=env, creationflags=NO_WINDOW)
        self.procs[key] = proc
        out_lines: list = []
        err_lines: list = []

        def pump(stream, name, sink):
            try:
                for line in iter(stream.readline, ""):
                    sink.append(line)
                    self._log(key, line, classify_line(line, name))
            finally:
                stream.close()

        threads = [threading.Thread(target=pump, args=(proc.stdout, "stdout", out_lines), daemon=True),
                   threading.Thread(target=pump, args=(proc.stderr, "stderr", err_lines), daemon=True)]
        for t in threads:
            t.start()
        timer = None
        if timeout and timeout > 0:
            timer = threading.Timer(timeout, self._timeout_kill, (key,))
            timer.daemon = True
            timer.start()
        rc = proc.wait()
        for t in threads:
            t.join(timeout=5)
        if timer:
            timer.cancel()
        flag = self.flags.pop(key, None)
        status = flag or ("success" if rc == 0 else "failed")
        return status, rc, "".join(out_lines), "".join(err_lines)

    # ---- vba ----------------------------------------------------------------
    def _run_vba(self, key, path):
        if not IS_WIN:
            msg = "VBA macros can only run on Windows with Microsoft Excel installed.\n"
            self._log(key, msg, "error")
            return "failed", 1, "", msg
        try:
            import pythoncom  # type: ignore
            import win32com.client  # type: ignore
        except ImportError:
            msg = "pywin32 is not installed.  Open Env Health Check and install 'pywin32'.\n"
            self._log(key, msg, "error")
            return "failed", 1, "", msg
        code = Path(path).read_text(encoding="utf-8", errors="replace")
        subs = vba_subs(code)
        if not subs:
            msg = "No public parameter-less Sub found in this module - nothing to run.\n"
            self._log(key, msg, "error")
            return "failed", 1, "", msg
        module_name = Path(path).stem
        sub = next((s for s in subs if s.lower() == module_name.lower()), subs[0])
        pythoncom.CoInitialize()
        try:
            excel = win32com.client.Dispatch("Excel.Application")
            excel.Visible = True
            wb = excel.Workbooks.Add()
            try:
                wb.VBProject.VBComponents.Import(str(path))
            except Exception as exc:  # noqa: BLE001
                msg = ("Excel refused to import the macro.\n"
                       "→ In Excel: File ▸ Options ▸ Trust Center ▸ Trust Center Settings ▸ Macro Settings ▸ "
                       "tick 'Trust access to the VBA project object model'.\n"
                       f"Details: {exc}\n")
                self._log(key, msg, "error")
                return "failed", 1, "", msg
            self._log(key, f"Running Sub '{sub}' (available: {', '.join(subs)})\n", "info")
            try:
                excel.Run(f"'{wb.Name}'!{sub}")
            except Exception as exc:  # noqa: BLE001
                msg = f"Macro '{sub}' raised an error: {exc}\n"
                self._log(key, msg, "error")
                return "failed", 1, "", msg
            out = f"Macro '{sub}' completed in workbook '{wb.Name}' (left open in Excel).\n"
            self._log(key, out, "success")
            return "success", 0, out, ""
        finally:
            pythoncom.CoUninitialize()


# =============================================================================
#  SCHEDULING LOGIC  (pure functions - easy to test)
# =============================================================================
def _hhmm(at: str):
    try:
        h, m = at.split(":")
        return max(0, min(23, int(h))), max(0, min(59, int(m)))
    except Exception:  # noqa: BLE001
        return 9, 0


def _weekday_set(s: dict) -> set:
    return {int(x) for x in (s.get("weekdays") or "").split(",") if x.strip().isdigit()}


def is_due(s: dict, now: datetime) -> bool:
    if not s.get("enabled"):
        return False
    last, created = parse_iso(s.get("last_fire")), parse_iso(s.get("created"))
    if s["kind"] == "interval":
        base = last or created or now
        return (now - base) >= timedelta(minutes=max(1, int(s.get("interval_min") or 60)))
    h, m = _hhmm(s.get("at") or "09:00")
    occ = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if s["kind"] == "weekly" and now.weekday() not in _weekday_set(s):
        return False
    if now < occ or (now - occ) > timedelta(minutes=15):      # don't fire hours late
        return False
    if created and created > occ:
        return False
    return last is None or last < occ


def next_run(s: dict, now: datetime | None = None):
    now = now or datetime.now()
    if not s.get("enabled"):
        return None
    last, created = parse_iso(s.get("last_fire")), parse_iso(s.get("created"))
    if s["kind"] == "interval":
        base = last or created or now
        return max(now, base + timedelta(minutes=max(1, int(s.get("interval_min") or 60))))
    h, m = _hhmm(s.get("at") or "09:00")
    days = _weekday_set(s) if s["kind"] == "weekly" else set(range(7))
    for offset in range(0, 9):
        cand = (now + timedelta(days=offset)).replace(hour=h, minute=m, second=0, microsecond=0)
        if cand.weekday() not in days:
            continue
        if cand <= now or (last and last >= cand):
            continue
        return cand
    return None


def describe_schedule(s: dict) -> str:
    if s["kind"] == "interval":
        return f"every {s.get('interval_min')} min"
    at = s.get("at") or "09:00"
    if s["kind"] == "weekly":
        names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        days = ",".join(names[d] for d in sorted(_weekday_set(s)) if d < 7) or "—"
        return f"{days} at {at}"
    return f"daily at {at}"


class FolderWatcher:
    """Polling watcher (no external deps). Fires once per NEW, fully-written file."""

    def __init__(self):
        self.seen: dict = {}
        self.pending: dict = {}

    @staticmethod
    def _matching(folder: str, pattern: str) -> dict:
        found = {}
        try:
            with os.scandir(folder) as it:
                for e in it:
                    if e.is_file() and not e.name.startswith(("~$", ".")) and fnmatch.fnmatch(e.name.lower(), pattern.lower()):
                        found[e.path] = e.stat().st_size
        except OSError:
            pass
        return found

    def poll(self, watchers: list) -> list:
        hits, now = [], time.monotonic()
        for w in watchers:
            if not w.get("enabled"):
                continue
            wid = w["id"]
            current = self._matching(w["folder"], w.get("pattern") or "*")
            if wid not in self.seen:                       # first poll = baseline, ignore existing files
                self.seen[wid] = set(current)
                continue
            for path, size in current.items():
                if path in self.seen[wid]:
                    continue
                prev = self.pending.get((wid, path))
                if prev is None or prev[0] != size:
                    self.pending[(wid, path)] = (size, now)
                elif now - prev[1] >= 2:                  # size stable for 2s -> fully written
                    self.seen[wid].add(path)
                    self.pending.pop((wid, path), None)
                    hits.append((w, path))
        return hits


# =============================================================================
#  ACHIEVEMENTS
# =============================================================================
ACHIEVEMENTS = [
    ("first",    "First Rite",         "Complete your first successful run",     lambda s: s["ok"] >= 1),
    ("ten",      "Apprentice",         "10 successful runs",                     lambda s: s["ok"] >= 10),
    ("hundred",  "Adept",              "100 successful runs",                    lambda s: s["ok"] >= 100),
    ("fivehund", "Techmarine",         "500 successful runs",                    lambda s: s["ok"] >= 500),
    ("streak3",  "Three-Day Vigil",    "Successful runs 3 days in a row",        lambda s: s["streak"] >= 3),
    ("streak7",  "Seven-Day Vigil",    "Successful runs 7 days in a row",        lambda s: s["streak"] >= 7),
    ("streak30", "Iron Discipline",    "Successful runs 30 days in a row",       lambda s: s["streak"] >= 30),
    ("flawless", "Flawless",           "Last 10 runs all succeeded",             lambda s: s["flawless"]),
    ("night",    "Night Owl",          "Run something between midnight and 4am", lambda s: s["night"]),
    ("polyglot", "Polyglot",           "Succeed with both Python and VBA",       lambda s: s["polyglot"]),
    ("pipeline", "Pipeline Master",    "Run a pipeline",                         lambda s: s["pipelines"] >= 1),
]
