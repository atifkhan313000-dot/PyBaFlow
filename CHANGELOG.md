# Changelog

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
