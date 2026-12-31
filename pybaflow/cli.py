"""Command-line interface: run saved scripts without opening the window.

Examples
--------
    python -m pybaflow                     # open the desktop app
    python -m pybaflow list                # scripts in your workspace
    python -m pybaflow params merge_excel_files
    python -m pybaflow run merge_excel_files --input-folder "C:\\data" --output-name merged
    python -m pybaflow history -n 10
    python -m pybaflow --version

Script parameters (argparse arguments or '# @param' header lines) are passed as
--name value. Dashes and underscores are interchangeable (--report-month and
--report_month both work). A flag with no value counts as true.
Runs started here are saved to Run History with source "cli".
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import APP_NAME, APP_VERSION, DB_FILE, IS_WIN, workspace_dir
from .database import Database
from .engine import ScriptRunner, build_cli, build_param_env, parse_params
from .util import fmt_duration

SCRIPT_EXTS = (".py", ".bas")


def workspace_scripts() -> list:
    """Script files the desktop app shows (same rules as the Command Center)."""
    try:
        names = [p.name for p in workspace_dir().iterdir() if p.is_file()]
    except OSError:
        return []
    return sorted((n for n in names if n.lower().endswith(SCRIPT_EXTS) and not n.startswith(("_", "."))),
                  key=str.lower)


def resolve_script(name: str) -> Path | None:
    """Find a script by path, by file name in the workspace, or by name without extension."""
    p = Path(name)
    if p.is_file():
        return p.resolve()
    ws = workspace_dir()
    for cand in (ws / name, *(ws / (name + ext) for ext in SCRIPT_EXTS)):
        if cand.is_file():
            return cand
    lower = name.lower()
    for n in workspace_scripts():
        if Path(n).stem.lower() == lower:
            return ws / n
    return None


def parse_param_args(tokens: list) -> dict:
    """['--a', '1', '--flag', '--b=x'] -> {'a': '1', 'flag': 'true', 'b': 'x'} (dashes become underscores)."""
    values, i = {}, 0
    while i < len(tokens):
        tok = tokens[i]
        if not tok.startswith("--") or tok == "--":
            raise SystemExit(f"Unexpected argument: {tok!r}. Script parameters look like --name value.")
        key = tok[2:]
        if "=" in key:
            key, val = key.split("=", 1)
            i += 1
        elif i + 1 < len(tokens) and not tokens[i + 1].startswith("--"):
            val = tokens[i + 1]
            i += 2
        else:
            val = "true"
            i += 1
        values[key.replace("-", "_")] = val
    return values


def _match_values(params: list, given: dict) -> tuple:
    """Map user keys onto real parameter names (case/dash-insensitive). Returns (values, unknown_keys)."""
    by_norm = {p.name.lower().replace("-", "_"): p.name for p in params}
    values, unknown = {}, []
    for k, v in given.items():
        real = by_norm.get(k.lower())
        if real is None:
            unknown.append(k)
        else:
            values[real] = v
    return values, unknown


def cmd_list(_args) -> int:
    names = workspace_scripts()
    print(f"Workspace: {workspace_dir()}")
    if not names:
        print("No scripts yet. Save a .py or .bas file in the workspace folder.")
        return 0
    for n in names:
        print(f"  {'VBA' if n.lower().endswith('.bas') else 'PY '}  {n}")
    return 0


def cmd_params(args) -> int:
    path = resolve_script(args.script)
    if not path:
        print(f"Script not found: {args.script}", file=sys.stderr)
        return 2
    if path.suffix.lower() != ".py":
        print(f"{path.name} is a VBA macro: it takes no parameters.")
        return 0
    params = parse_params(path.read_text(encoding="utf-8", errors="replace"))
    if not params:
        print(f"{path.name} has no parameters.")
        return 0
    print(f"{path.name} parameters:")
    for p in params:
        bits = [p.type]
        if p.default:
            bits.append(f"default {p.default}")
        if p.required:
            bits.append("required")
        if p.choices:
            bits.append("one of " + ", ".join(map(str, p.choices)))
        line = f"  --{p.name.replace('_', '-'):<22} ({'; '.join(bits)})"
        if p.help:
            line += f"  {p.help}"
        print(line)
    return 0


def cmd_run(args, extra: list) -> int:
    path = resolve_script(args.script)
    if not path:
        print(f"Script not found: {args.script}  (try: python -m pybaflow list)", file=sys.stderr)
        return 2
    kind = "vba" if path.suffix.lower() == ".bas" else "python"
    if kind == "vba" and not IS_WIN:
        print("VBA macros can only run on Windows with Microsoft Excel installed.", file=sys.stderr)
        return 2
    given = parse_param_args(extra)
    params = parse_params(path.read_text(encoding="utf-8", errors="replace")) if kind == "python" else []
    values, unknown = _match_values(params, given)
    if unknown:
        known = ", ".join("--" + p.name.replace("_", "-") for p in params) or "none"
        print(f"Unknown parameter(s): {', '.join('--' + u for u in unknown)}. This script takes: {known}",
              file=sys.stderr)
        return 2
    # argparse "required", plus header file/folder params with no default (the script can't run without them)
    missing = [p.name for p in params if p.name not in values and not p.default
               and (p.required or (p.source == "header" and p.type in ("file", "folder")))]
    if missing:
        print("Missing required parameter(s): " + ", ".join("--" + m.replace("_", "-") for m in missing),
              file=sys.stderr)
        return 2
    vals = {p.name: p.default for p in params}
    vals.update(values)
    db = Database(DB_FILE)

    def emit(event):
        if event[0] == "log" and not args.quiet:
            sys.stdout.write(event[2])
            sys.stdout.flush()

    runner = ScriptRunner(emit, db)
    res = runner.execute(path.name, path.name, path, kind, args=build_cli(params, vals),
                         env_extra=build_param_env(params, vals), timeout=args.timeout, source="cli")
    if res is None:
        print("Could not start the run.", file=sys.stderr)
        return 1
    if args.quiet:
        print(f"{path.name}: {res.status} (exit {res.exit_code}, {fmt_duration(res.duration)})")
    if res.status == "success":
        return 0
    return res.exit_code if isinstance(res.exit_code, int) and res.exit_code > 0 else 1


def cmd_history(args) -> int:
    db = Database(DB_FILE)
    rows = db.list_runs(script=args.script, limit=args.n)
    if not rows:
        print("No runs yet.")
        return 0
    for r in rows:
        print(f"  #{r['id']:<5} {r['started']}  {r['status']:<8} {fmt_duration(r['duration'] or 0):>7}  "
              f"{r['script']}  ({r['source']})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="pybaflow", description=f"{APP_NAME}: run your Python and VBA automations.",
                                 allow_abbrev=False)
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {APP_VERSION}")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("gui", help="open the desktop app (default)")
    sub.add_parser("list", help="list scripts in the workspace")
    p = sub.add_parser("params", help="show a script's parameters")
    p.add_argument("script")
    r = sub.add_parser("run", help="run a script; pass its parameters as --name value", allow_abbrev=False,
                       epilog="Example: pybaflow run merge_excel_files --input-folder C:\\data")
    r.add_argument("script", help="file name, name without extension, or a path")
    r.add_argument("--timeout", type=int, default=0, help="kill the run after N seconds (0 = no limit)")
    r.add_argument("--quiet", action="store_true", help="print only the final result")
    h = sub.add_parser("history", help="show recent runs")
    h.add_argument("-n", type=int, default=20, help="how many runs to show")
    h.add_argument("--script", default=None, help="only this script")
    return ap


def main(argv: list | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    for stream in (sys.stdout, sys.stderr):   # Windows consoles choke on the run log's symbols
        try:
            stream.reconfigure(errors="replace")
        except Exception:  # noqa: BLE001
            pass
    ap = build_parser()
    if argv and argv[0] == "run":
        # everything after the script name (except our own options) belongs to the script
        args, extra = ap.parse_known_args(argv)
        return cmd_run(args, extra)
    args = ap.parse_args(argv)
    if args.cmd in (None, "gui"):
        from .ui import main as gui_main
        gui_main()
        return 0
    return {"list": cmd_list, "params": cmd_params, "history": cmd_history}[args.cmd](args)
