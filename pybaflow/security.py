"""Master-password hashing and storage (no UI)."""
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
from .util import *  # noqa: F401,F403

# =============================================================================
#  SECURITY UTILITIES
# =============================================================================
PBKDF2_ITERATIONS = 600_000          # OWASP guidance for PBKDF2-HMAC-SHA256
LEGACY_ITERATIONS = 100_000          # what v2.0 used


def hash_password(password: str, salt: bytes | None = None, iterations: int = PBKDF2_ITERATIONS) -> tuple:
    if salt is None:
        salt = os.urandom(16)
    hashed = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hashed.hex(), salt.hex()


def verify_password(stored_hash: str, stored_salt: str, attempt: str, iterations: int = LEGACY_ITERATIONS) -> bool:
    salt = bytes.fromhex(stored_salt)
    attempt_hash, _ = hash_password(attempt, salt, iterations)
    return hmac.compare_digest(attempt_hash, stored_hash)      # constant-time compare


def migrate_legacy_auth() -> None:
    """Reuse the password created by v2.0 (it lived inside the workspace folder)."""
    if AUTH_FILE.exists():
        return
    for folder in {str(CFG["workspace"]), LEGACY_WORKSPACE}:
        legacy = Path(folder) / LEGACY_AUTH_NAME
        try:
            if legacy.exists():
                shutil.copy2(legacy, AUTH_FILE)
                return
        except Exception:  # noqa: BLE001
            pass


def load_auth():
    try:
        return json.loads(AUTH_FILE.read_text(encoding="utf-8")) if AUTH_FILE.exists() else None
    except Exception:  # noqa: BLE001
        return None


def save_auth(password: str) -> None:
    h, s = hash_password(password, iterations=PBKDF2_ITERATIONS)
    AUTH_FILE.write_text(json.dumps({"hash": h, "salt": s, "iterations": PBKDF2_ITERATIONS}), encoding="utf-8")


def check_password(password: str) -> bool:
    """Verify against the stored credential, transparently upgrading old hashes."""
    creds = load_auth()
    if not creds:
        return False
    iters = int(creds.get("iterations", LEGACY_ITERATIONS))
    ok = verify_password(creds["hash"], creds["salt"], password, iters)
    if not ok and "iterations" not in creds and password != password.strip():
        # v2.0 stripped whitespace before hashing
        ok = verify_password(creds["hash"], creds["salt"], password.strip(), iters)
        password = password.strip()
    if ok and iters < PBKDF2_ITERATIONS:
        try:
            save_auth(password)
        except Exception:  # noqa: BLE001
            pass
    return ok
