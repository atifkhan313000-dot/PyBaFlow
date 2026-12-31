"""Small helpers shared by the engine and the UI (no UI)."""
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
from .config import *  # noqa: F401,F403

# =============================================================================
#  SMALL HELPERS
# =============================================================================
def now_iso() -> str:
    return datetime.now().isoformat(sep=" ", timespec="seconds")


def parse_iso(value):
    try:
        return datetime.fromisoformat(value) if value else None
    except Exception:  # noqa: BLE001
        return None


def fmt_duration(sec) -> str:
    if sec is None:
        return "—"
    if sec < 1:
        return f"{sec * 1000:.0f} ms"
    if sec < 60:
        return f"{sec:.1f}s"
    m, s = divmod(int(sec), 60)
    return f"{m}m {s:02d}s"


def time_ago(iso_str) -> str:
    dt = parse_iso(iso_str)
    if not dt:
        return "never"
    secs = (datetime.now() - dt).total_seconds()
    if secs < 60:
        return "just now"
    if secs < 3600:
        return f"{int(secs // 60)}m ago"
    if secs < 86400:
        return f"{int(secs // 3600)}h ago"
    if secs < 86400 * 7:
        return f"{int(secs // 86400)}d ago"
    return dt.strftime("%d %b %Y")


def safe_name(name: str) -> str:
    """Strip anything that could escape the workspace or break a Windows filename."""
    name = re.sub(r"[^\w\- .]", "_", name.strip())
    name = name.strip(" .")
    return name[:80]


def open_path(path) -> None:
    try:
        if IS_WIN:
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception as exc:  # noqa: BLE001
        print(f"[OPEN] {exc}")


def fuzzy_score(query: str, text: str):
    """Subsequence fuzzy match. Returns a score (higher = better) or None."""
    q, t = query.lower().strip(), text.lower()
    if not q:
        return 0.0
    score, ti, last = 0.0, 0, -2
    for ch in q:
        idx = t.find(ch, ti)
        if idx < 0:
            return None
        score += 10 if idx == last + 1 else 1
        if idx == 0 or t[idx - 1] in " _-:/":
            score += 5
        last, ti = idx, idx + 1
    return score - len(t) * 0.01


def try_import(name: str):
    try:
        return importlib.import_module(name)
    except Exception:  # noqa: BLE001
        return None


def classify_line(line: str, stream: str) -> str:
    low = line.lower()
    if re.search(r"traceback|error|exception|fatal|\bfailed\b", low):
        return "error"
    if "warn" in low:
        return "warning"
    if "✅" in line or re.search(r"\b(success|completed|done)\b", low):
        return "success"
    return "stderr" if stream == "stderr" else "out"
