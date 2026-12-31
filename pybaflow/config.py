"""Config, paths and app constants (no UI)."""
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

APP_NAME = "PyBaFlow"
APP_VERSION = "3.4"
IS_WIN = os.name == "nt"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WIN else 0
SANDBOX_KEY = "__sandbox__"



# =============================================================================
#  CONFIG & PATHS
# =============================================================================
CONFIG_DIR = Path(os.environ.get("APPDATA") or (Path.home() / ".config")) / "FinprimesEngine"
CONFIG_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE = CONFIG_DIR / "config.json"
DB_FILE = CONFIG_DIR / "engine.db"
AUTH_FILE = CONFIG_DIR / "auth.json"
DRAFT_FILE = CONFIG_DIR / "scratch_draft.json"
VERSIONS_DIR = CONFIG_DIR / "versions"
HOLIDAYS_FILE = CONFIG_DIR / "holidays.txt"      # one YYYY-MM-DD per line, used by smart schedules
RECEIPTS_FILE = CONFIG_DIR / "receipts.jsonl"   # tamper-evident run receipts
SNAPSHOT_DIR = CONFIG_DIR / "snapshots"         # copies of files taken before each run (for Undo)
VAULT_FILE = CONFIG_DIR / "vault.json"          # encrypted secrets (# @secret NAME in scripts)
LEGACY_AUTH_NAME = ".finprime_engine_auth.json"
LEGACY_WORKSPACE = r"D:\FinPrime's pys"


def _default_workspace() -> str:
    if IS_WIN and os.path.isdir(LEGACY_WORKSPACE):
        return LEGACY_WORKSPACE
    return str(Path.home() / "FinPrime's pys")


class Config:
    DEFAULTS = {
        "workspace": "",
        "theme": "Matrix Blue",
        "matrix_rain": True,
        "themed_text": True,
        "sound": False,
        "auto_lock_minutes": 10,
        "run_timeout_s": 0,
        "notify_after_s": 10,
        "minimize_to_tray": False,
        "python_path": "",
        "glitch": True,
        "glitch_level": "Normal",
        "weekend": [5, 6],              # Mon=0 ... Sun=6; Sat-Sun by default
        "snapshot_before_run": True,    # copy the files a run may change, so it can be undone
        "snapshot_max_mb": 200,
        "block_risky_scripts": False,   # True = refuse to run scripts with high-risk findings
        "start_view": "dev",            # the page PyBaFlow opens on
    }

    def __init__(self):
        self.data = dict(self.DEFAULTS)
        try:
            if CONFIG_FILE.exists():
                self.data.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
        except Exception as exc:  # noqa: BLE001
            print(f"[CONFIG] could not read config: {exc}")
        if not self.data.get("workspace"):
            self.data["workspace"] = _default_workspace()

    def __getitem__(self, key):
        return self.data.get(key, self.DEFAULTS.get(key))

    def __setitem__(self, key, value):
        self.data[key] = value

    def save(self):
        try:
            CONFIG_FILE.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            print(f"[CONFIG] could not save config: {exc}")


CFG = Config()


def workspace_dir() -> Path:
    p = Path(CFG["workspace"])
    p.mkdir(parents=True, exist_ok=True)
    return p


def output_dir() -> Path:
    p = workspace_dir() / "outputs"
    p.mkdir(parents=True, exist_ok=True)
    return p
