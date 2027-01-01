PyBaFlow

A desktop home for your Python scripts and Excel VBA macros. Pick a script, fill in a form, press Run. PyBaFlow checks the script for risky code first, keeps a copy of every file it changes, and lets you undo.

Made for people who automate office work (finance, accounts, reports) and want their scripts to be safe, repeatable and easy for anyone on the team to run.

Windows, Python 3.10+. Works offline.

What it does

Run scripts without touching code

Drop .py and .bas files into your workspace folder and they show up in the app.
PyBaFlow reads what each script needs (argparse arguments or # @param lines) and builds a form for it.
Live output while it runs, and every run saved in Run History.

Stay safe

Script Guard checks every script before it runs: downloads, deleting folders, hidden code, reading saved passwords. You see what it found and decide.
Safe installs: package names are checked for look-alike fakes, and with pip 26+ brand-new releases (under 7 days old) are skipped, which blocks most hijacked packages.
Secrets vault: passwords and API keys are stored encrypted (Argon2id + AES-GCM). A script asks with # @secret NAME, each script needs your approval, and secrets are masked in logs.
Master password with a lockout that survives a restart.

Trust the results

Undo: files a script changes are copied first, so you can put them back.
Dry run: runs on temporary copies and shows what would change.
Output checks: add lines like # @check balanced Debit = Credit or # @check not_blank Amount, and every Excel/CSV the run produces is checked. A failed check marks the run amber and lists the rows.
Excel diff: compare two files cell by cell.
Run receipts: a tamper-evident record of every run (script hash, input and output file hashes).
Evidence packs: one zip with the log, receipt, hashes and package list, for audits.

Day to day

Plain-English schedules with working days and holidays: last working day of the month at 18:00.
Failure explainer: says why a run failed and what to try.
Dev View: scripts, code, and runs with what changed, on one screen.
Doctor: one command that checks your setup and tells you how to fix each problem.
Ask Claude (optional): write or fix a script with Claude Code or your own API key. Generated code is shown to you first and never runs by itself.
Install
git clone https://github.com/atifkhan313000-dot/PyBaFlow.git
cd PyBaFlow
python -m pip install -r requirements.txt
python PyBaFlow.py doctor
python PyBaFlow.py

For Excel VBA macros on Windows, also run python -m pip install pywin32.

The samples folder has three ready scripts: compare two sheets, merge Excel files, remove duplicates.

Command line

Everything in the app also works from a terminal, a .bat file or Windows Task Scheduler:

python PyBaFlow.py list                                   # scripts in your workspace
python PyBaFlow.py params merge_excel_files               # what a script asks for
python PyBaFlow.py run merge_excel_files --input-folder "C:\data"
python PyBaFlow.py run merge_excel_files --input-folder "C:\data" --simulate   # dry run
python PyBaFlow.py scan my_script                         # Script Guard check
python PyBaFlow.py undo my_script                         # undo the last run's file changes
python PyBaFlow.py diff old.xlsx new.xlsx                 # compare cell by cell
python PyBaFlow.py explain 42                             # why did run 42 fail?
python PyBaFlow.py when "last working day of the month at 18:00"
python PyBaFlow.py receipts --verify                      # has the run history been edited?
python PyBaFlow.py doctor                                 # check your setup
Writing a script for PyBaFlow

Any normal Python script works. To get a form, either use argparse or add header lines:

python
# @param input_folder: folder -- Folder with the Excel files
# @param month: str = Jan -- Report month
# @check not_blank Invoice No, Amount
# @check balanced Debit = Credit

Parameters arrive as --name value (argparse) or as environment variables FP_PARAM_<NAME>. Save outputs to FP_OUTPUT_DIR.

Tests
python -m pytest

Built by Atif Khan, Hyderabad. See CHANGELOG.md for what changed in each version.
