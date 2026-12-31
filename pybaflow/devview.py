"""Dev View: the developer home screen (script list | code | runs and diff) plus "Ask Claude".

Built on top of the existing window: `build(app, frame)` fills the page, `refresh(app)`
updates it. Colours and widgets come from pybaflow.ui at call time, so themes keep working.
"""
from __future__ import annotations

import re
import subprocess
import threading
from pathlib import Path

KEYWORDS = r"\b(import|from|as|def|class|return|if|elif|else|for|while|in|not|and|or|with|try|except|finally|raise|lambda|None|True|False|print|Sub|End|Function|Dim|Set)\b"


def _ui():
    from . import ui
    return ui


def git_status(folder: Path) -> dict:
    """{file name: 'M'/'A'/'?'...} for a workspace that is a git repo; {} otherwise."""
    if not (Path(folder) / ".git").exists():
        return {}
    try:
        out = subprocess.run(["git", "-C", str(folder), "status", "--porcelain"], capture_output=True, text=True,
                             timeout=5, creationflags=0x08000000 if hasattr(subprocess, "STARTUPINFO") else 0).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    res = {}
    for line in out.splitlines():
        if len(line) > 3:
            res[Path(line[3:].strip().strip('"')).name] = (line[:2].strip() or "M")[0]
    return res


def cli_command(name: str, params: list, saved: dict) -> str:
    stem = Path(name).stem
    bits = [f"pybaflow run {stem}"]
    for p in params:
        v = saved.get(p.name) or p.default
        if v:
            v = f'"{v}"' if " " in str(v) else str(v)
            bits.append(f"--{p.name.replace('_', '-')} {v}")
    return " ".join(bits)


# ------------------------------------------------------------------------------ build
def build(app, v):
    import tkinter as tk
    U = _ui()
    ctk = U.ctk
    v.grid_columnconfigure(1, weight=1)
    v.grid_rowconfigure(0, weight=1)
    app.dev_selected = None

    # left: scripts
    left = ctk.CTkFrame(v, fg_color=U.COLOR_CARD_SURFACE, corner_radius=14, border_width=1,
                        border_color=U.COLOR_BORDER, width=260)
    left.grid(row=0, column=0, sticky="nsw", padx=(0, 12))
    left.grid_propagate(False)
    U.make_button(left, "✨ Ask Claude", lambda: ask_claude_dialog(app), "primary", 228, 38).pack(padx=16, pady=(16, 10))
    U.make_label(left, "Scripts", 12, True, muted=True).pack(anchor="w", padx=18)
    app.dev_list = ctk.CTkScrollableFrame(left, fg_color="transparent")
    app.dev_list.pack(fill="both", expand=True, padx=6, pady=(4, 6))
    app.dev_sched = U.make_label(left, "", 11, muted=True, justify="left", wraplength=220)
    app.dev_sched.pack(anchor="w", padx=18, pady=(0, 14))

    # centre: code
    mid = ctk.CTkFrame(v, fg_color=U.COLOR_CARD_SURFACE, corner_radius=14, border_width=1, border_color=U.COLOR_BORDER)
    mid.grid(row=0, column=1, sticky="nsew")
    mid.grid_rowconfigure(1, weight=1)
    mid.grid_columnconfigure(0, weight=1)
    head = ctk.CTkFrame(mid, fg_color="transparent")
    head.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
    app.dev_title = U.make_label(head, "Pick a script", 15, True)
    app.dev_title.pack(side="left")
    app.dev_badge = U.make_label(head, "", 11)
    app.dev_badge.pack(side="left", padx=10)
    U.make_button(head, "▶ Run", lambda: _run(app, False), "success", 90).pack(side="right")
    U.make_button(head, "🧪 Dry run", lambda: _run(app, True), "ghost", 110).pack(side="right", padx=8)
    U.make_button(head, "📝 Edit", lambda: app.dev_selected and app.edit_script(app.dev_selected), "ghost", 80).pack(side="right")
    U.make_button(head, "✨ Fix / change with Claude", lambda: ask_claude_dialog(app, edit=True), "ghost", 210).pack(side="right", padx=8)
    wrap = ctk.CTkFrame(mid, fg_color=U.COLOR_EDITOR_BG, corner_radius=10)
    wrap.grid(row=1, column=0, sticky="nsew", padx=14)
    app.dev_code = tk.Text(wrap, wrap="none", bd=0, highlightthickness=0, padx=10, pady=10,
                           bg=U.COLOR_EDITOR_BG, fg=U.COLOR_TEXT_MAIN, insertbackground=U.COLOR_TEXT_MAIN,
                           font=(U.FONT_MONO, 11), state="disabled")
    app.dev_code.pack(fill="both", expand=True)
    for tag, color in (("kw", "#FF7B72"), ("str", "#A5D6FF"), ("com", "#8B96A5"), ("check", "#3FB950"),
                       ("ln", "#6E7681")):
        app.dev_code.tag_configure(tag, foreground=color)
    cli = ctk.CTkFrame(mid, fg_color="transparent")
    cli.grid(row=2, column=0, sticky="ew", padx=14, pady=10)
    U.make_label(cli, "Run from a terminal:", 11, muted=True).pack(side="left")
    app.dev_cli = U.make_entry(cli, width=520)
    app.dev_cli.pack(side="left", fill="x", expand=True, padx=8)
    U.make_button(cli, "Copy", lambda: _copy(app, app.dev_cli.get()), "ghost", 70).pack(side="left")

    # right: runs + diff
    right = ctk.CTkFrame(v, fg_color=U.COLOR_CARD_SURFACE, corner_radius=14, border_width=1,
                         border_color=U.COLOR_BORDER, width=380)
    right.grid(row=0, column=2, sticky="nse", padx=(12, 0))
    right.grid_propagate(False)
    U.make_label(right, "Recent runs", 13, True).pack(anchor="w", padx=16, pady=(14, 6))
    app.dev_runs = ctk.CTkFrame(right, fg_color="transparent")
    app.dev_runs.pack(fill="x", padx=10)
    U.make_label(right, "What the last run changed", 13, True).pack(anchor="w", padx=16, pady=(14, 6))
    app.dev_diff = U.make_console_box(right)
    app.dev_diff.pack(fill="both", expand=True, padx=12)
    row = ctk.CTkFrame(right, fg_color="transparent")
    row.pack(fill="x", padx=12, pady=12)
    U.make_button(row, "↩ Undo last run", lambda: _undo_last(app), "ghost", 170).pack(side="left")
    U.make_button(row, "📦 Evidence", lambda: _evidence_last(app), "ghost", 120).pack(side="right")


# ------------------------------------------------------------------------------ refresh
def refresh(app):
    U = _ui()
    ctk = U.ctk
    for w in app.dev_list.winfo_children():
        w.destroy()
    files = app.list_script_files()
    git = git_status(U.workspace_dir())
    if app.dev_selected not in files:
        app.dev_selected = files[0] if files else None
    for f in files:
        last = app.last_runs.get(f) or {}
        dot = {"success": "●", "failed": "●", "warning": "●"}.get(last.get("status"), "○")
        label = f"{dot}  {f}" + (f"   {git[f]}" if f in git else "")
        b = ctk.CTkButton(app.dev_list, text=label, anchor="w", height=32, corner_radius=8,
                          fg_color=U.COLOR_BORDER if f == app.dev_selected else "transparent",
                          hover_color=U.COLOR_BORDER, text_color=U.COLOR_TEXT_MAIN,
                          font=ctk.CTkFont(family=U.FONT_MONO, size=12),
                          command=lambda f=f: _select(app, f))
        b.pack(fill="x", pady=1)
    try:
        lines = [f"{s['target'].split(':', 1)[-1]} · {U.describe_schedule(s)}" for s in app.db.schedules()][:5]
    except Exception:  # noqa: BLE001
        lines = []
    app.dev_sched.configure(text=("Schedules\n" + "\n".join(lines)) if lines else "No schedules yet")
    _show_script(app)


def _select(app, f):
    app.dev_selected = f
    refresh(app)


def _show_script(app):
    U = _ui()
    f = app.dev_selected
    box = app.dev_code
    box.configure(state="normal")
    box.delete("1.0", "end")
    if not f:
        app.dev_title.configure(text="No scripts yet: press Ask Claude to write one")
        box.configure(state="disabled")
        return
    path = U.workspace_dir() / f
    try:
        code = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        code = f"# could not read: {exc}"
    for i, line in enumerate(code.splitlines()[:2000], 1):
        box.insert("end", f"{i:>4}  ", "ln")
        start = box.index("end-1c")
        box.insert("end", line + "\n")
        if re.match(r"\s*#\s*@check", line):
            box.tag_add("check", start, f"{start} lineend")
            continue
        for m in re.finditer(KEYWORDS, line):
            box.tag_add("kw", f"{start}+{m.start()}c", f"{start}+{m.end()}c")
        for m in re.finditer(r"(\"[^\"\n]*\"|'[^'\n]*')", line):
            box.tag_add("str", f"{start}+{m.start()}c", f"{start}+{m.end()}c")
        c = re.search(r"(^|\s)(#|').*$", line) if not f.lower().endswith(".py") else re.search(r"#.*$", line)
        if c:
            box.tag_add("com", f"{start}+{c.start()}c", f"{start} lineend")
    box.configure(state="disabled")
    app.dev_title.configure(text=f)
    from .guard import scan_file
    try:
        lvl = scan_file(path).level
    except Exception:  # noqa: BLE001
        lvl = "unknown"
    params = app.script_params(f)
    app.dev_badge.configure(text=f"Guard: {lvl}  ·  {len(params)} params",
                            text_color={"high": U.COLOR_DANGER_HOVER, "medium": U.COLOR_WARN}.get(lvl, U.COLOR_SUCCESS))
    app.dev_cli.delete(0, "end")
    app.dev_cli.insert(0, cli_command(f, params, app.db.get_last_params(f)))
    _show_runs(app, f)


def _show_runs(app, f):
    U = _ui()
    for w in app.dev_runs.winfo_children():
        w.destroy()
    runs = app.db.list_runs(script=f, limit=6)
    if not runs:
        U.make_label(app.dev_runs, "Not run yet", 11, muted=True).pack(anchor="w", padx=6)
    for r in runs:
        color = {"success": U.COLOR_SUCCESS, "failed": U.COLOR_DANGER_HOVER}.get(r["status"], U.COLOR_WARN)
        U.make_label(app.dev_runs, f"#{r['id']}  {r['status']:<8} {r['started'][5:16]}  {U.fmt_duration(r['duration'])}",
                     11).pack(anchor="w", padx=6, pady=1)
        app.dev_runs.winfo_children()[-1].configure(text_color=color)
    box = app.dev_diff
    U.tk_text(box).configure(state="normal")
    U.tk_text(box).delete("1.0", "end")
    snap = app._snapshot_for(runs[0]) if runs else None
    if snap is None or not snap.has_changes:
        U.console_write(box, "The last run changed no files (or Undo was off).\n", "dim")
        return
    ch = snap.manifest["changes"]
    U.console_write(box, f"{snap.summary()}\n", "info")
    from .xldiff import diff_files
    for p in ch["changed"][:3]:
        try:
            d = diff_files(snap.original_copy(p), p, Path(p).suffix)
            U.console_write(box, f"\n{Path(p).name}\n{d.summary(limit=12)}\n", "out")
        except Exception:  # noqa: BLE001
            U.console_write(box, f"\n{Path(p).name}: changed\n", "out")
    for p in ch["created"][:5]:
        U.console_write(box, f"+ new file {Path(p).name}\n", "success")
    for p in ch["deleted"][:5]:
        U.console_write(box, f"- deleted {Path(p).name}\n", "error")


def _run(app, dry):
    if app.dev_selected:
        app.launch(app.dev_selected, dry_run=dry)


def _copy(app, text):
    app.clipboard_clear()
    app.clipboard_append(text)
    app.toast("Command copied", "success", 1400)


def _last_run(app):
    if not app.dev_selected:
        return None
    runs = app.db.list_runs(script=app.dev_selected, limit=1)
    return runs[0] if runs else None


def _undo_last(app):
    run = _last_run(app)
    if run:
        app.selected_run = run
        app.undo_selected_run()
        refresh(app)


def _evidence_last(app):
    run = _last_run(app)
    if run:
        app.selected_run = run
        app.export_evidence()


# ------------------------------------------------------------------------------ Ask Claude
def ask_claude_dialog(app, edit: bool = False):
    import tkinter as tk
    U = _ui()
    ctk = U.ctk
    from . import claude_bridge as cb
    from . import vault as V
    vlt = None
    try:
        vlt = V.get_vault(U.VAULT_FILE) if V.available() else None
    except Exception:  # noqa: BLE001
        vlt = None
    via, info = cb.detect(vlt)
    dlg = U.Modal(app, "Ask Claude", 640, 470)
    U.make_label(dlg, "✨ Ask Claude", 17, True).pack(anchor="w", padx=24, pady=(18, 2))
    how = {"cli": "Connected to your Claude (Claude Code on this PC).",
           "api": "Connected with your Anthropic API key from the vault."}.get(via, info)
    U.make_label(dlg, how, 11, muted=True, wraplength=590, justify="left").pack(anchor="w", padx=24)
    target = app.dev_selected if edit else None
    U.make_label(dlg, (f"What should change in {target}?" if target else "What should the new script do?"),
                 12, True).pack(anchor="w", padx=24, pady=(14, 4))
    box = ctk.CTkTextbox(dlg, height=150, corner_radius=10, border_width=1, border_color=U.COLOR_BORDER,
                         fg_color=U.COLOR_BG_MAIN, wrap="word")
    box.pack(fill="x", padx=24)
    box.insert("1.0", "" if target else "Merge all Excel files in a folder into one sheet, remove duplicate "
                                         "invoice numbers and check that Debit equals Credit.")
    last = None
    if target:
        runs = app.db.list_runs(script=target, limit=1)
        last = runs[0] if runs and runs[0]["status"] in ("failed", "timeout") else None
    fix_var = tk.BooleanVar(value=bool(last))
    if last:
        ctk.CTkCheckBox(dlg, text="Also fix the error from its last run", variable=fix_var).pack(anchor="w", padx=24, pady=8)
    U.make_label(dlg, "Claude's script opens in the Script Builder. Nothing runs until you check it and press Run.",
                 11, muted=True, wraplength=590, justify="left").pack(anchor="w", padx=24, pady=(8, 0))
    status = U.make_label(dlg, "", 11)
    status.pack(anchor="w", padx=24)
    row = ctk.CTkFrame(dlg, fg_color="transparent")
    row.pack(side="bottom", fill="x", padx=24, pady=16)

    def go():
        task = box.get("1.0", "end").strip()
        if not via:
            status.configure(text=info)
            return
        existing = None
        if target:
            try:
                existing = (U.workspace_dir() / target).read_text(encoding="utf-8", errors="replace")
            except OSError:
                existing = None
        err = (last["stderr"] or "") if (last and fix_var.get()) else None
        status.configure(text="Claude is writing… (this can take a minute)")
        btn.configure(state="disabled")

        def work():
            try:
                res = cb.write_script(task, existing, err, vlt)
                app.events.put(("call", lambda: _claude_done(app, dlg, res, target)))
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                app.events.put(("call", lambda: (status.configure(text=msg[:220]), btn.configure(state="normal"))))
        threading.Thread(target=work, daemon=True).start()

    U.make_button(row, "Cancel", dlg.close, "ghost", 100).pack(side="right", padx=(8, 0))
    btn = U.make_button(row, "✨ Ask Claude", go, "primary", 150)
    btn.pack(side="right")


def _claude_done(app, dlg, res, target):
    try:
        dlg.close()
    except Exception:  # noqa: BLE001
        pass
    if not app.confirm_discard_editor():
        return
    if target:
        app.load_into_editor(target)
    else:
        app.new_script()
        app.entry_name.delete(0, "end")
        app.entry_name.insert(0, "claude_script")
    app.editor.set(res["code"])
    app.select_view("builder")
    lvl = res["guard"].level
    if lvl == "high":
        app.toast("Claude's script has HIGH-risk findings - read it carefully before saving.", "error", 7000)
    else:
        app.toast(f"Claude wrote it (Script Guard: {lvl}). Check it, Save, then Run or Dry run.", "success", 5000)
