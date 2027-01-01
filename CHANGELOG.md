# Changelog

## 3.4
New in this version. Everything works offline unless noted.

**Safety**
- Script Guard: checks every script for risky code before it runs (downloads, deleting folders, hidden
  code, reading saved passwords) and shows what it found. `pybaflow scan <script>` does the same from a terminal.
- Safe installs: package names are checked for look-alike fakes (`pybaflow check-package`), and with
  pip 26+ brand-new releases (under 7 days old) are skipped, which blocks most hijacked packages.
- Start-up hook check: `pybaflow hooks` lists `.pth` files that run code every time Python starts.
- Secrets vault: passwords and API keys are stored encrypted (Argon2id + AES-GCM). A script asks for one with
  `# @secret NAME`, and each script needs your approval before it gets a secret. Secrets are masked in run logs.
- The login lockout now survives a restart.

**Trust your results**
- Run receipts: each run is recorded in a tamper-evident chain (script hash, input and output file hashes).
  `pybaflow receipts --verify` shows if anything was edited, and `--file` shows which runs touched a file.
- Undo: files a script changes are copied first, so `pybaflow undo <script>` puts them back.
- Dry run (`--simulate`): runs on temporary copies and shows what would change.
- Output checks: add `# @check` lines to a script (no blanks, no duplicates, debit = credit, dates in the month,
  a column total) and every run's Excel/CSV output is checked. A failed check marks the run amber and lists the rows.
- Excel diff: `pybaflow diff old.xlsx new.xlsx` compares two files cell by cell.
- Evidence packs: `pybaflow evidence <run id>` zips the log, receipt, hashes and package list for an audit.

**Easier day to day**
- Failure explainer: `pybaflow explain <run id>` says in plain English why a run failed and what to try.
- Smart schedules in plain English, with working days and holidays:
  `pybaflow when "last working day of the month at 18:00"`.
- Dev View home screen: scripts, code, and runs with their diff side by side.
- Ask Claude (optional): write or fix a script with Claude Code or your own API key. Generated code is shown
  to you first and never runs by itself.
- `pybaflow doctor`: checks Python (the app's and the one scripts use), packages, pip, Excel and pywin32,
  settings, workspace, disk space, run history, receipts, master password, vault and start-up hooks,
  and says how to fix each problem. Read only. `--json` for scripts.

**Fixes**
- The command line keeps the real file-name case on Windows.
- Spaces in secret names become underscores.

## 3.3 (part 2)
- The 6,000-line single file is now a package, `pybaflow/`:
  `config`, `util`, `security`, `database`, `engine` (no window needed) and `ui` (the desktop app).
  `python PyBaFlow.py` still opens the app exactly as before.
- New command line, so scripts can run from a terminal, a .bat file or Windows Task Scheduler:
  - `python PyBaFlow.py list`: scripts in your workspace
  - `python PyBaFlow.py params <script>`: what a script asks for
  - `python PyBaFlow.py run <script> --name value`: run it (saved to Run History as "cli")
  - `python PyBaFlow.py history`: recent runs
  - `python -m pybaflow ...` works the same way
- 25 automated tests (`python -m pytest`) for parameter detection, the run engine,
  schedules, the password check, the database and the command line.
- Fix: saving a password always records the iteration count it was really hashed with.

## 3.3 (part 1)
- Sample scripts, requirements.txt, personal path removed.
