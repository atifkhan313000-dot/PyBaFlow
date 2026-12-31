"""PyBaFlow - Python + VBA automation hub.

Package layout:
    config     - paths, settings, app constants
    util       - small shared helpers
    security   - master password hashing
    database   - SQLite run history, schedules, pipelines, watchers
    engine     - script analysis, execution engine, scheduling, achievements
    guard      - Script Guard: risky-code scan, package look-alike check, log redaction
    vault      - encrypted secrets (# @secret NAME)
    snapshots  - backups before each run + Undo
    receipts   - tamper-evident run receipts
    checks     - output data checks (# @check ...)
    xldiff     - Excel/CSV cell-by-cell diff
    explain    - plain-English failure explanations
    smartcal   - working-day / holiday / plain-English schedules
    ui         - the desktop window (customtkinter)
    cli        - command line: python -m pybaflow run <script> --param value

Only `ui` needs customtkinter; everything else runs headless.
"""
__version__ = "3.4"
