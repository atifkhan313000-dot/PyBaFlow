"""PyBaFlow - Python + VBA automation hub.

Package layout (v3.3):
    config    - paths, settings, app constants
    util      - small shared helpers
    security  - master password hashing
    database  - SQLite run history, schedules, pipelines, watchers
    engine    - script analysis, execution engine, scheduling, achievements
    ui        - the desktop window (customtkinter)
    cli       - command line: python -m pybaflow run <script> --param value

Only `ui` needs customtkinter; everything else runs headless.
"""
__version__ = "3.3"
