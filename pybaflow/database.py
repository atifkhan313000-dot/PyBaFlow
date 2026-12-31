"""SQLite run history, favourites, schedules, pipelines, watchers (no UI)."""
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
from .security import *  # noqa: F401,F403
from .guard import redact

# =============================================================================
#  DATABASE  (run history, favourites/tags, schedules, pipelines, watchers)
# =============================================================================
SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, script TEXT NOT NULL, kind TEXT,
    started TEXT NOT NULL, duration REAL, exit_code INTEGER, status TEXT,
    stdout TEXT, stderr TEXT, args TEXT, source TEXT, outputs TEXT);
CREATE INDEX IF NOT EXISTS idx_runs_script  ON runs(script);
CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started);
CREATE TABLE IF NOT EXISTS script_meta(
    name TEXT PRIMARY KEY, favorite INTEGER DEFAULT 0, tags TEXT DEFAULT '',
    last_params TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS schedules(
    id INTEGER PRIMARY KEY AUTOINCREMENT, target TEXT NOT NULL, kind TEXT NOT NULL,
    at TEXT DEFAULT '09:00', weekdays TEXT DEFAULT '', interval_min INTEGER DEFAULT 60,
    enabled INTEGER DEFAULT 1, last_fire TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS pipelines(
    name TEXT PRIMARY KEY, steps TEXT NOT NULL, stop_on_fail INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS watchers(
    id INTEGER PRIMARY KEY AUTOINCREMENT, folder TEXT NOT NULL, pattern TEXT DEFAULT '*.xlsx',
    target TEXT NOT NULL, enabled INTEGER DEFAULT 1, fired INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
"""

MAX_STORED_OUTPUT = 200_000


def _spec_text(d: dict) -> str:
    spec = d.get("spec") or ""
    return spec if isinstance(spec, str) else json.dumps(spec)


class Database:
    """Thin thread-safe SQLite wrapper (one short-lived connection per call)."""

    def __init__(self, path: Path):
        self.path = str(path)
        self._lock = threading.Lock()
        with self._lock:
            con = sqlite3.connect(self.path, timeout=15)
            con.executescript(SCHEMA)
            cols = {r[1] for r in con.execute("PRAGMA table_info(schedules)")}
            if "spec" not in cols:                       # v3.3: smart working-day rules
                con.execute("ALTER TABLE schedules ADD COLUMN spec TEXT DEFAULT ''")
            # retention: keep the newest 5000 runs
            con.execute("DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY id DESC LIMIT 5000)")
            con.commit()
            con.close()

    def q(self, sql: str, params=()) -> list:
        with self._lock:
            con = sqlite3.connect(self.path, timeout=15)
            con.row_factory = sqlite3.Row
            try:
                return [dict(r) for r in con.execute(sql, params).fetchall()]
            finally:
                con.close()

    def x(self, sql: str, params=()) -> int:
        with self._lock:
            con = sqlite3.connect(self.path, timeout=15)
            try:
                cur = con.execute(sql, params)
                con.commit()
                return cur.lastrowid or 0
            finally:
                con.close()

    def q1(self, sql: str, params=()):
        rows = self.q(sql, params)
        return rows[0] if rows else None

    # ---- runs ---------------------------------------------------------------
    def add_run(self, res: "RunResult") -> int:
        return self.x(
            "INSERT INTO runs(script,kind,started,duration,exit_code,status,stdout,stderr,args,source,outputs)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (res.script, res.kind, res.started, res.duration, res.exit_code, res.status,
             redact(res.stdout[-MAX_STORED_OUTPUT:]), redact(res.stderr[-MAX_STORED_OUTPUT:]),
             json.dumps(res.args), res.source, json.dumps(res.outputs)))

    def get_run(self, run_id: int):
        return self.q1("SELECT * FROM runs WHERE id=?", (run_id,))

    def list_runs(self, script: str | None = None, status: str | None = None, limit: int = 500) -> list:
        sql, params = "SELECT id,script,kind,started,duration,exit_code,status,source,outputs FROM runs WHERE 1=1", []
        if script and script != "All scripts":
            sql += " AND script=?"
            params.append(script)
        if status and status != "Any status":
            sql += " AND status=?"
            params.append(status)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        return self.q(sql, params)

    def clear_runs(self, script: str | None = None) -> None:
        if script:
            self.x("DELETE FROM runs WHERE script=?", (script,))
        else:
            self.x("DELETE FROM runs")

    def last_runs_by_script(self) -> dict:
        rows = self.q(
            "SELECT r.script, r.started, r.duration, r.status, r.outputs, c.n FROM runs r "
            "JOIN (SELECT script, MAX(id) mid, COUNT(*) n FROM runs GROUP BY script) c ON r.id=c.mid")
        return {r["script"]: r for r in rows}

    # ---- stats for the dashboard -------------------------------------------
    def overview(self) -> dict:
        today = datetime.now().strftime("%Y-%m-%d")
        week = (datetime.now() - timedelta(days=6)).strftime("%Y-%m-%d")
        runs_today = self.q1("SELECT COUNT(*) c FROM runs WHERE substr(started,1,10)=?", (today,))["c"]
        w = self.q1("SELECT COUNT(*) n, SUM(status='success') ok, AVG(duration) avg_d "
                    "FROM runs WHERE substr(started,1,10)>=?", (week,))
        fail = self.q1("SELECT script, started FROM runs WHERE status IN ('failed','timeout') ORDER BY id DESC LIMIT 1")
        n = w["n"] or 0
        return {"runs_today": runs_today, "week_runs": n,
                "success_rate": (100.0 * (w["ok"] or 0) / n) if n else None,
                "avg_duration": w["avg_d"], "last_failure": fail}

    def daily_counts(self, days: int = 7) -> list:
        out = []
        for i in range(days - 1, -1, -1):
            d = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
            r = self.q1("SELECT SUM(status='success') ok, SUM(status!='success') bad "
                        "FROM runs WHERE substr(started,1,10)=?", (d,))
            out.append((d, r["ok"] or 0, r["bad"] or 0))
        return out

    def recent_runs(self, limit: int = 8) -> list:
        return self.q("SELECT id,script,started,duration,status FROM runs ORDER BY id DESC LIMIT ?", (limit,))

    def achievement_stats(self) -> dict:
        tot = self.q1("SELECT COUNT(*) n, SUM(status='success') ok FROM runs")
        days = [r["d"] for r in self.q("SELECT DISTINCT substr(started,1,10) d FROM runs "
                                       "WHERE status='success' ORDER BY d DESC")]
        streak, cursor = 0, datetime.now().date()
        if days and days[0] != cursor.strftime("%Y-%m-%d"):
            cursor -= timedelta(days=1)          # streak stays alive until end of the next day
        for d in days:
            if d == cursor.strftime("%Y-%m-%d"):
                streak += 1
                cursor -= timedelta(days=1)
            else:
                break
        last10 = self.q("SELECT status FROM runs ORDER BY id DESC LIMIT 10")
        night = self.q1("SELECT COUNT(*) c FROM runs WHERE CAST(substr(started,12,2) AS INTEGER) < 4")["c"]
        kinds = {r["kind"] for r in self.q("SELECT DISTINCT kind FROM runs WHERE status='success'")}
        return {"total": tot["n"] or 0, "ok": tot["ok"] or 0, "streak": streak,
                "flawless": len(last10) == 10 and all(r["status"] == "success" for r in last10),
                "night": night > 0, "polyglot": {"python", "vba"} <= kinds,
                "pipelines": int(self.kv_get("pipeline_runs", "0"))}

    # ---- script meta --------------------------------------------------------
    def meta_all(self) -> dict:
        out = {}
        for r in self.q("SELECT * FROM script_meta"):
            r["tags"] = [t for t in (r["tags"] or "").split(",") if t]
            out[r["name"]] = r
        return out

    def _ensure_meta(self, name: str) -> None:
        self.x("INSERT OR IGNORE INTO script_meta(name) VALUES(?)", (name,))

    def set_favorite(self, name: str, fav: bool) -> None:
        self._ensure_meta(name)
        self.x("UPDATE script_meta SET favorite=? WHERE name=?", (1 if fav else 0, name))

    def set_tags(self, name: str, tags: list) -> None:
        self._ensure_meta(name)
        self.x("UPDATE script_meta SET tags=? WHERE name=?", (",".join(tags), name))

    def get_last_params(self, name: str) -> dict:
        r = self.q1("SELECT last_params FROM script_meta WHERE name=?", (name,))
        try:
            return json.loads(r["last_params"]) if r and r["last_params"] else {}
        except Exception:  # noqa: BLE001
            return {}

    def set_last_params(self, name: str, values: dict) -> None:
        self._ensure_meta(name)
        self.x("UPDATE script_meta SET last_params=? WHERE name=?", (json.dumps(values), name))

    def rename_meta(self, old: str, new: str) -> None:
        self.x("UPDATE script_meta SET name=? WHERE name=?", (new, old))

    # ---- schedules / pipelines / watchers -----------------------------------
    def schedules(self) -> list:
        return self.q("SELECT * FROM schedules ORDER BY id")

    def add_schedule(self, d: dict) -> int:
        return self.x("INSERT INTO schedules(target,kind,at,weekdays,interval_min,enabled,created,spec)"
                      " VALUES(?,?,?,?,?,1,?,?)",
                      (d["target"], d["kind"], d.get("at", "09:00"), d.get("weekdays", ""),
                       int(d.get("interval_min", 60)), now_iso(), _spec_text(d)))

    def update_schedule(self, sid: int, d: dict) -> None:
        self.x("UPDATE schedules SET target=?,kind=?,at=?,weekdays=?,interval_min=?,spec=? WHERE id=?",
               (d["target"], d["kind"], d.get("at", "09:00"), d.get("weekdays", ""),
                int(d.get("interval_min", 60)), _spec_text(d), sid))

    def toggle_schedule(self, sid: int, enabled: bool) -> None:
        self.x("UPDATE schedules SET enabled=? WHERE id=?", (1 if enabled else 0, sid))

    def mark_fired(self, sid: int) -> None:
        self.x("UPDATE schedules SET last_fire=? WHERE id=?", (now_iso(), sid))

    def delete_schedule(self, sid: int) -> None:
        self.x("DELETE FROM schedules WHERE id=?", (sid,))

    def pipelines(self) -> list:
        rows = self.q("SELECT * FROM pipelines ORDER BY name")
        for r in rows:
            try:
                r["steps"] = json.loads(r["steps"])
            except Exception:  # noqa: BLE001
                r["steps"] = []
        return rows

    def get_pipeline(self, name: str):
        for p in self.pipelines():
            if p["name"] == name:
                return p
        return None

    def save_pipeline(self, name: str, steps: list, stop_on_fail: bool, old_name: str | None = None) -> None:
        if old_name and old_name != name:
            self.x("DELETE FROM pipelines WHERE name=?", (old_name,))
        self.x("INSERT OR REPLACE INTO pipelines(name,steps,stop_on_fail) VALUES(?,?,?)",
               (name, json.dumps(steps), 1 if stop_on_fail else 0))

    def delete_pipeline(self, name: str) -> None:
        self.x("DELETE FROM pipelines WHERE name=?", (name,))

    def watchers(self) -> list:
        return self.q("SELECT * FROM watchers ORDER BY id")

    def add_watcher(self, d: dict) -> None:
        self.x("INSERT INTO watchers(folder,pattern,target,enabled) VALUES(?,?,?,1)",
               (d["folder"], d.get("pattern", "*.xlsx"), d["target"]))

    def toggle_watcher(self, wid: int, enabled: bool) -> None:
        self.x("UPDATE watchers SET enabled=? WHERE id=?", (1 if enabled else 0, wid))

    def bump_watcher(self, wid: int) -> None:
        self.x("UPDATE watchers SET fired=fired+1 WHERE id=?", (wid,))

    def delete_watcher(self, wid: int) -> None:
        self.x("DELETE FROM watchers WHERE id=?", (wid,))

    # ---- key/value ----------------------------------------------------------
    def kv_get(self, key: str, default: str = "") -> str:
        r = self.q1("SELECT value FROM kv WHERE key=?", (key,))
        return r["value"] if r else default

    def kv_set(self, key: str, value: str) -> None:
        self.x("INSERT OR REPLACE INTO kv(key,value) VALUES(?,?)", (key, value))
