"""`pybaflow doctor`: one command that checks everything PyBaFlow needs, and says how to fix what is wrong.

Read only: it never installs, deletes, or changes a setting. Each check returns a Check with
level "ok", "info", "warn" or "bad". Exit code: 0 all fine, 1 warnings, 2 problems.
"""
from __future__ import annotations

import importlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from . import config

LEVELS = {"ok": 0, "info": 0, "warn": 1, "bad": 2}
MARK = {"ok": "OK  ", "info": "INFO", "warn": "WARN", "bad": "FAIL"}
REQUIRED = [("customtkinter", "customtkinter"), ("pandas", "pandas"), ("openpyxl", "openpyxl"),
            ("PIL", "Pillow"), ("cryptography", "cryptography")]
OPTIONAL = [("send2trash", "send2trash", "deletes go to the Recycle Bin"),
            ("pystray", "pystray", "minimize to the system tray"),
            ("plyer", "plyer", "desktop notifications"),
            ("tkinterdnd2", "tkinterdnd2", "drag and drop files onto scripts")]
MIN_FREE_GB = 1.0


@dataclass
class Check:
    name: str
    level: str
    message: str
    fix: str = ""


def _version_of(module) -> str:
    return str(getattr(module, "__version__", "") or getattr(module, "VERSION", "") or "installed")


# ----------------------------------------------------------------------------- the checks
def check_python() -> Check:
    v = sys.version_info
    text = f"Python {v.major}.{v.minor}.{v.micro} ({sys.executable})"
    if v < (3, 10):
        return Check("App Python", "bad", text + " is too old", "Install Python 3.10 or newer from python.org")
    return Check("App Python", "ok", text)


def check_script_python(cfg=None) -> Check:
    """Scripts run with the Python set in Settings, which can differ from the one running the app."""
    cfg = cfg or config.CFG
    exe = str(cfg.data.get("python_path") or "").strip() or sys.executable
    found = exe if Path(exe).is_file() else shutil.which(exe)
    if not found:
        return Check("Script Python", "bad", f"'{exe}' was not found, so scripts cannot run",
                     "Settings > Python path: pick python.exe, or leave it empty to use the app's Python")
    try:
        out = subprocess.run([found, "-c", "import sys; print('%d.%d.%d' % sys.version_info[:3])"],
                             capture_output=True, text=True, timeout=20,
                             creationflags=config.NO_WINDOW).stdout.strip()
    except Exception as e:  # noqa: BLE001
        return Check("Script Python", "bad", f"{found} did not start ({type(e).__name__})",
                     "Reinstall that Python, or change Settings > Python path")
    if not out:
        return Check("Script Python", "bad", f"{found} did not answer", "Change Settings > Python path")
    if tuple(int(x) for x in out.split(".")[:2]) < (3, 8):
        return Check("Script Python", "warn", f"Python {out} at {found} is old", "Use Python 3.10 or newer")
    same = Path(found).resolve() == Path(sys.executable).resolve()
    return Check("Script Python", "ok", f"Python {out}" + (" (same as the app)" if same else f" at {found}"))


def check_packages() -> list:
    out = []
    for mod, pip_name in REQUIRED:
        try:
            m = importlib.import_module(mod)
            out.append(Check(f"Package {pip_name}", "ok", _version_of(m)))
        except Exception:  # noqa: BLE001
            out.append(Check(f"Package {pip_name}", "bad", "missing (the app needs it)",
                             f"python -m pip install {pip_name}"))
    missing = []
    for mod, pip_name, why in OPTIONAL:
        try:
            importlib.import_module(mod)
        except Exception:  # noqa: BLE001
            missing.append(f"{pip_name} ({why})")
    if missing:
        out.append(Check("Optional packages", "info", "not installed: " + ", ".join(missing),
                         "Only if you want those features"))
    else:
        out.append(Check("Optional packages", "ok", "all installed"))
    return out


def check_pip() -> Check:
    try:
        import pip
        v = pip.__version__
    except Exception:  # noqa: BLE001
        return Check("pip", "warn", "not found", "python -m ensurepip --upgrade")
    try:
        major = int(v.split(".")[0])
    except ValueError:
        major = 0
    if major < 26:
        return Check("pip", "warn", f"pip {v}: cannot skip brand-new package releases",
                     "python -m pip install --upgrade pip  (pip 26+ lets PyBaFlow skip releases younger than "
                     "7 days, which blocks most hijacked packages)")
    return Check("pip", "ok", f"pip {v}, new-release cooldown available")


def check_excel() -> Check:
    if not config.IS_WIN:
        return Check("Excel / VBA", "info", "VBA macros run only on Windows with Excel")
    try:
        importlib.import_module("win32com.client")
    except Exception:  # noqa: BLE001
        return Check("Excel / VBA", "warn", "pywin32 is not installed, so VBA macros cannot run",
                     "python -m pip install pywin32")
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Excel.Application\CLSID"):
            pass
    except Exception:  # noqa: BLE001
        return Check("Excel / VBA", "warn", "Excel does not look installed on this PC",
                     "Install Microsoft Excel to run .bas macros (Python scripts work without it)")
    return Check("Excel / VBA", "ok", "Excel and pywin32 found")


def check_settings() -> Check:
    f = config.CONFIG_FILE
    if not f.exists():
        return Check("Settings file", "info", "not saved yet, using defaults")
    try:
        json.loads(f.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return Check("Settings file", "bad", f"{f} is damaged, so your settings are not loaded",
                     "Rename it to config.bad.json and open PyBaFlow; it writes a fresh one")
    return Check("Settings file", "ok", str(f))


def _writable(folder: Path) -> bool:
    probe = folder / ".pybaflow-doctor-probe"
    try:
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def check_workspace(cfg=None) -> list:
    cfg = cfg or config.CFG
    ws = Path(str(cfg.data.get("workspace") or ""))
    if not ws.is_dir():
        return [Check("Workspace", "warn", f"{ws} does not exist yet",
                      "Open PyBaFlow once (it creates the folder), or pick your scripts folder in Settings > Workspace")]
    out = []
    n = sum(1 for p in ws.iterdir() if p.suffix.lower() in (".py", ".bas") and not p.name.startswith("_"))
    if not _writable(ws):
        out.append(Check("Workspace", "bad", f"{ws} is read-only, so outputs cannot be saved",
                         "Pick a folder you can write to"))
    else:
        out.append(Check("Workspace", "ok" if n else "info", f"{ws} ({n} script{'s' if n != 1 else ''})",
                         "" if n else "Add .py or .bas files, or use File > New script"))
    try:
        free = shutil.disk_usage(ws).free / 1e9
        if free < MIN_FREE_GB:
            out.append(Check("Disk space", "warn", f"only {free:.1f} GB free on the workspace drive",
                             "Free some space: run snapshots and outputs need room"))
        else:
            out.append(Check("Disk space", "ok", f"{free:.0f} GB free"))
    except OSError:
        pass
    return out


def check_database(path=None) -> Check:
    path = Path(path or config.DB_FILE)
    if not path.exists():
        return Check("Run history", "info", "no runs yet")
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        try:
            ok = con.execute("PRAGMA quick_check").fetchone()[0]
            runs = con.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        finally:
            con.close()
    except Exception as e:  # noqa: BLE001
        return Check("Run history", "bad", f"cannot open {path.name} ({type(e).__name__})",
                     "Close other PyBaFlow windows; if it stays, rename engine.db and restart (history starts fresh)")
    if ok != "ok":
        return Check("Run history", "bad", f"database check failed: {ok}",
                     "Rename engine.db to engine.bad.db and restart; keep the old file for recovery")
    return Check("Run history", "ok", f"{runs} runs, database healthy")


def check_receipts(path=None) -> Check:
    from . import receipts
    path = Path(path or config.RECEIPTS_FILE)
    if not path.exists():
        return Check("Run receipts", "info", "no receipts yet")
    ok, msg, _n = receipts.verify(path)
    if not ok:
        return Check("Run receipts", "bad", "the receipt chain was edited: " + msg,
                     "Someone or something changed receipts.jsonl. Keep a copy and check recent runs")
    return Check("Run receipts", "ok", msg)


def check_password() -> Check:
    from . import security
    creds = security.load_auth()
    if not creds:
        return Check("Master password", "warn", "not set, so anyone at this PC can open PyBaFlow",
                     "Set one when the app asks, or in Settings")
    if int(creds.get("iterations") or security.LEGACY_ITERATIONS) < security.PBKDF2_ITERATIONS:
        return Check("Master password", "info", "stored with an older, weaker hash",
                     "It upgrades itself the next time you log in")
    return Check("Master password", "ok", "set, strong hash")


def check_vault() -> Check:
    from . import vault
    if not vault.available():
        return Check("Secrets vault", "warn", "cryptography is missing, so saved secrets cannot be opened",
                     "python -m pip install cryptography")
    if not config.VAULT_FILE.exists():
        return Check("Secrets vault", "info", "no secrets saved")
    return Check("Secrets vault", "ok", "encrypted vault found")


def check_hooks() -> Check:
    from . import guard
    hooks = guard.startup_hooks()
    if not hooks:
        return Check("Start-up hooks", "ok", "no .pth files that run code")
    return Check("Start-up hooks", "info", f"{len(hooks)} file(s) run code when Python starts",
                 "Run 'pybaflow hooks' and make sure you know each one")


def check_claude() -> Check:
    from . import claude_bridge
    kind, detail = claude_bridge.detect()
    if kind == "cli":
        return Check("Ask Claude", "ok", f"Claude Code found ({detail})")
    return Check("Ask Claude", "info", "not set up (optional)", "Install Claude Code, or save an API key in the vault")


ALL = [check_python, check_script_python, check_packages, check_pip, check_excel, check_settings, check_workspace,
       check_database, check_receipts, check_password, check_vault, check_hooks, check_claude]


def run_all(checks=None) -> list:
    out = []
    for fn in checks or ALL:
        try:
            r = fn()
        except Exception as e:  # noqa: BLE001  one broken check never stops the others
            r = Check(fn.__name__.replace("check_", "").replace("_", " ").title(), "warn",
                      f"could not check ({type(e).__name__}: {e})")
        out.extend(r if isinstance(r, list) else [r])
    return out


def exit_code(results) -> int:
    return max((LEVELS[r.level] for r in results), default=0)


def report(results, as_json: bool = False) -> str:
    if as_json:
        return json.dumps([asdict(r) for r in results], indent=2)
    lines = [f"{config.APP_NAME} {config.APP_VERSION} doctor", ""]
    for r in results:
        lines.append(f"[{MARK[r.level]}] {r.name}: {r.message}")
        if r.fix and r.level != "ok":
            lines.append(f"        fix: {r.fix}")
    bad = sum(r.level == "bad" for r in results)
    warn = sum(r.level == "warn" for r in results)
    lines += ["", "All good." if not bad and not warn else
              f"{bad} problem{'s' if bad != 1 else ''}, {warn} warning{'s' if warn != 1 else ''}."]
    return "\n".join(lines)
