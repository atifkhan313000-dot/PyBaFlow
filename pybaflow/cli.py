"""Command-line interface: run saved scripts without opening the window.

Examples
--------
    python -m pybaflow                     # open the desktop app
    python -m pybaflow list                # scripts in your workspace
    python -m pybaflow params merge_excel_files
    python -m pybaflow run merge_excel_files --input-folder "C:\\data" --output-name merged
    python -m pybaflow history -n 10
    python -m pybaflow --version

Safety and audit tools (all offline):
    python -m pybaflow scan <script>            # Script Guard check without running
    python -m pybaflow check-package <name>     # look-alike / fake package check before pip install
    python -m pybaflow hooks                    # Python start-up hooks (.pth) that run code
    python -m pybaflow receipts [--verify] [--file F]
    python -m pybaflow undo <script> [--dry-run]
    python -m pybaflow diff old.xlsx new.xlsx
    python -m pybaflow explain <run id>
    python -m pybaflow evidence <run id>        # zip: log, receipt, hashes, packages
    python -m pybaflow when "last working day of the month at 18:00"
    python -m pybaflow doctor [--json]          # check Python, packages, Excel, settings and safety in one go

Script parameters (argparse arguments or '# @param' header lines) are passed as
--name value. Dashes and underscores are interchangeable (--report-month and
--report_month both work). A flag with no value counts as true.
Runs started here are saved to Run History with source "cli".
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import (APP_NAME, APP_VERSION, CFG, DB_FILE, HOLIDAYS_FILE, IS_WIN, RECEIPTS_FILE, SNAPSHOT_DIR,
                     workspace_dir)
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
    if p.is_file() and (p.parent != Path(".") or not (workspace_dir() / name).is_file()):
        return _real_case(p.resolve())
    ws = workspace_dir()
    for cand in (ws / name, *(ws / (name + ext) for ext in SCRIPT_EXTS)):
        if cand.is_file():
            return _real_case(cand)
    lower = name.lower()
    for n in workspace_scripts():
        if Path(n).stem.lower() == lower:
            return ws / n
    return None


def _real_case(path: Path) -> Path:
    """Windows ignores letter case: return the file's name exactly as it is on disk."""
    try:
        for entry in path.parent.iterdir():
            if entry.name.lower() == path.name.lower():
                return entry
    except OSError:
        pass
    return path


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
    if not args.trust:
        from . import guard
        rep = guard.scan_file(path)
        if rep.level == "high":
            print(rep.summary(), file=sys.stderr)
            print("Not run: Script Guard found high-risk code. If you wrote this script or fully trust it, "
                  "run again with --trust.", file=sys.stderr)
            return 3
    db = Database(DB_FILE)

    def emit(event):
        if event[0] == "log" and not args.quiet:
            try:
                sys.stdout.write(event[2])
                sys.stdout.flush()
            except (BrokenPipeError, OSError):      # output piped into `head` etc.
                pass

    runner = ScriptRunner(emit, db)
    res = runner.execute(path.name, path.name, path, kind, args=build_cli(params, vals),
                         env_extra=build_param_env(params, vals), timeout=args.timeout, source="cli",
                         dry_run=args.simulate)
    if res is None:
        print("Could not start the run.", file=sys.stderr)
        return 1
    if args.quiet:
        print(f"{path.name}: {res.status} (exit {res.exit_code}, {fmt_duration(res.duration)})")
    if res.status == "success":
        return 0
    if res.status == "warning":          # ran fine, but an @check rule failed
        return 4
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


def cmd_scan(args) -> int:
    from . import guard
    path = resolve_script(args.script)
    if not path:
        print(f"Script not found: {args.script}", file=sys.stderr)
        return 2
    rep = guard.scan_file(path)
    print(f"{path.name}  (sha256 {rep.sha256[:16]}...)")
    print(rep.summary())
    return {"clean": 0, "low": 0, "medium": 1, "high": 3}[rep.level]


def cmd_check_package(args) -> int:
    from . import guard
    worst = 0
    for name in args.names:
        verdict, msg = guard.check_package_name(name)
        print(f"{verdict.upper():9} {msg}")
        worst = max(worst, {"ok": 0, "unknown": 1, "lookalike": 3, "invalid": 3}[verdict])
    return worst


def cmd_hooks(_args) -> int:
    from . import guard
    hooks = guard.startup_hooks()
    if not hooks:
        print("No Python start-up hooks that run code were found.")
        return 0
    print("These files run code every time Python starts (normal for some tools, e.g. editable installs;")
    print("unexpected ones can be malware - recent attacks hid in *.pth files):")
    for path, digest in hooks:
        print(f"  {path}  sha256 {digest[:16]}...")
    return 0


def cmd_receipts(args) -> int:
    from . import receipts
    if args.verify:
        ok, msg, _n = receipts.verify(RECEIPTS_FILE)
        print(("OK: " if ok else "TAMPERED: ") + msg)
        return 0 if ok else 3
    if args.file:
        hits = receipts.find_by_file(RECEIPTS_FILE, args.file)
        if not hits:
            print("No run receipts mention this file (by content or path).")
            return 1
        for role, r in hits:
            print(f"  #{r['seq']} {r['time']}  {role} of {r['script']} ({r['status']}), "
                  f"script sha256 {str(r.get('script_sha256'))[:12]}...")
        return 0
    recs = receipts.read(RECEIPTS_FILE, args.n)
    if not recs:
        print("No receipts yet.")
        return 0
    for r in recs:
        print(f"  #{r.get('seq')} {r.get('time')}  {r.get('status', '?'):8} {r.get('script')}  "
              f"in:{len(r.get('inputs', []))} out:{len(r.get('outputs', []))}")
    return 0


def cmd_undo(args) -> int:
    from .snapshots import find_for_run, list_snapshots
    name = args.script
    p = resolve_script(name)
    key = p.name if p else name
    snap = find_for_run(SNAPSHOT_DIR, key)
    if snap is None:
        avail = sorted({s.manifest.get("key") for s in list_snapshots(SNAPSHOT_DIR)})
        print(f"No undo snapshot for {key}." + (f" Available: {', '.join(avail)}" if avail else ""), file=sys.stderr)
        return 2
    if snap.manifest.get("undone"):
        print(f"The last run of {key} was already undone at {snap.manifest['undone']}.")
        return 1
    print(f"Last run of {key} ({snap.manifest['created']}): {snap.summary()}")
    actions = snap.undo(dry_run=args.dry_run)
    for what, path in actions:
        print(f"  {'would ' if args.dry_run else ''}{what}: {path}")
    if not args.dry_run:
        print("Done. Files the run created were moved to the snapshot folder, not deleted:")
        print(f"  {snap.folder / 'removed_by_undo'}")
    return 0


def cmd_diff(args) -> int:
    from .xldiff import diff_files
    try:
        d = diff_files(args.old, args.new)
    except (OSError, ValueError) as exc:
        print(f"Can't compare: {exc}", file=sys.stderr)
        return 2
    print(d.summary(limit=args.n))
    return 0 if d.same else 1


def cmd_explain(args) -> int:
    from .explain import explain
    db = Database(DB_FILE)
    run = db.get_run(args.run_id)
    if not run:
        print(f"No run #{args.run_id}.", file=sys.stderr)
        return 2
    tips = explain(run.get("stderr") or "", run.get("stdout") or "", run.get("exit_code"), run.get("status"))
    print(f"Run #{run['id']} {run['script']} - {run['status']}")
    for t in tips or ["Nothing recognised in the error output."]:
        print(f"  • {t}")
    return 0


def cmd_evidence(args) -> int:
    from .evidence import build, find_receipt
    db = Database(DB_FILE)
    run = db.get_run(args.run_id)
    if not run:
        print(f"No run #{args.run_id}.", file=sys.stderr)
        return 2
    rec = find_receipt(RECEIPTS_FILE, run["id"], run["script"], run["started"])
    dest = build(run, resolve_script(run["script"]), rec, args.out or (workspace_dir() / "outputs" / "evidence"))
    print(f"Evidence pack: {dest}" + ("" if rec else "  (no receipt found for this run)"))
    return 0


def cmd_when(args) -> int:
    from datetime import datetime
    from . import smartcal
    try:
        spec = smartcal.parse_rule(" ".join(args.rule))
    except smartcal.RuleError as exc:
        print(exc, file=sys.stderr)
        return 2
    weekend = CFG["weekend"] if isinstance(CFG["weekend"], list) else smartcal.DEFAULT_WEEKEND
    print(f"Understood: {smartcal.describe(spec)}")
    for d in smartcal.occurrences(spec, datetime.now(), args.n, weekend, smartcal.load_holidays(HOLIDAYS_FILE)):
        print("  " + d.strftime("%a %d %b %Y  %H:%M"))
    return 0


def cmd_doctor(args) -> int:
    from . import doctor
    results = doctor.run_all()
    print(doctor.report(results, as_json=args.json))
    return doctor.exit_code(results)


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
    r.add_argument("--trust", action="store_true", help="run even if Script Guard finds high-risk code")
    r.add_argument("--simulate", action="store_true",
                   help="dry run: use temporary copies of the input files and show what would change")
    sc = sub.add_parser("scan", help="Script Guard: check a script for risky code without running it")
    sc.add_argument("script")
    cp = sub.add_parser("check-package", help="check package names for look-alike fakes before installing")
    cp.add_argument("names", nargs="+")
    sub.add_parser("hooks", help="list Python start-up hooks (.pth files) that run code")
    rc = sub.add_parser("receipts", help="tamper-evident run receipts")
    rc.add_argument("--verify", action="store_true", help="check the chain has not been edited")
    rc.add_argument("--file", help="which runs used or produced this file?")
    rc.add_argument("-n", type=int, default=20)
    u = sub.add_parser("undo", help="undo the file changes made by a script's last run")
    u.add_argument("script")
    u.add_argument("--dry-run", action="store_true", help="only show what would be restored")
    d = sub.add_parser("diff", help="compare two Excel/CSV files cell by cell")
    d.add_argument("old")
    d.add_argument("new")
    d.add_argument("-n", type=int, default=60, help="how many changed cells to list")
    e = sub.add_parser("explain", help="explain a failed run in plain English")
    e.add_argument("run_id", type=int)
    ev = sub.add_parser("evidence", help="zip an evidence pack for a run (log, receipt, hashes)")
    ev.add_argument("run_id", type=int)
    ev.add_argument("--out", help="folder for the zip (default: outputs/evidence)")
    w = sub.add_parser("when", help="test a plain-English schedule and show the next run times")
    w.add_argument("rule", nargs="+")
    w.add_argument("-n", type=int, default=5)
    dr = sub.add_parser("doctor", help="check Python, packages, Excel, settings and safety; says how to fix problems")
    dr.add_argument("--json", action="store_true", help="print the results as JSON")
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
    return {"list": cmd_list, "params": cmd_params, "history": cmd_history, "scan": cmd_scan,
            "check-package": cmd_check_package, "hooks": cmd_hooks, "receipts": cmd_receipts, "undo": cmd_undo,
            "diff": cmd_diff, "explain": cmd_explain, "when": cmd_when, "evidence": cmd_evidence,
            "doctor": cmd_doctor}[args.cmd](args)
