"""Snapshots and Undo: copy the files a run may change before it starts.

Before a run, PyBaFlow copies (a) the files and folders given as parameters and
(b) the outputs folder, into %APPDATA%\\FinprimesEngine\\snapshots\\<run-key>.
After the run it records what was created, changed or deleted. "Undo run"
puts every changed file back and removes files the run created, so a script that
overwrote the wrong Excel file can be reversed in one click.

Limits: only files under the watched paths are protected; big folders are skipped
once the size cap is reached (the run still happens, with a warning).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from datetime import datetime
from pathlib import Path

SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules"}
MANIFEST = "manifest.json"


def _sig(p: Path):
    try:
        st = p.stat()
        return [st.st_size, int(st.st_mtime_ns)]
    except OSError:
        return None


def _iter_files(root: Path, limit: int = 20000):
    if root.is_file():
        yield root
        return
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            if fn.startswith("~$"):            # Excel lock files
                continue
            yield Path(dirpath) / fn
            n += 1
            if n >= limit:
                return


def _safe_name(s: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in s)[:80]


class Snapshot:
    def __init__(self, folder: Path, manifest: dict):
        self.folder = folder
        self.manifest = manifest

    # ---- create ------------------------------------------------------------------
    @classmethod
    def take(cls, store: Path, key: str, paths: list, max_bytes: int = 200 * 1024 * 1024):
        """Copy every file under `paths` (files or folders). Returns a Snapshot."""
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        folder = Path(store) / f"{stamp}_{_safe_name(key)}"
        files_dir = folder / "files"
        files_dir.mkdir(parents=True, exist_ok=True)
        roots, files, total, skipped = [], {}, 0, []
        for raw in paths:
            if not raw:
                continue
            root = Path(raw).expanduser()
            try:
                root = root.resolve()
            except OSError:
                continue
            if not root.exists() or str(root).startswith(str(Path(store).resolve())):
                continue
            roots.append(str(root))
            for f in _iter_files(root):
                key_path = str(f)
                if key_path in files or f.is_symlink():
                    continue
                sig = _sig(f)
                if sig is None:
                    continue
                if total + sig[0] > max_bytes:
                    skipped.append(key_path)
                    continue
                blob = hashlib.sha1(key_path.encode("utf-8", "surrogatepass")).hexdigest()
                try:
                    shutil.copy2(f, files_dir / blob)
                except OSError:
                    skipped.append(key_path)
                    continue
                files[key_path] = {"blob": blob, "sig": sig}
                total += sig[0]
        manifest = {"key": key, "created": datetime.now().isoformat(timespec="seconds"), "roots": roots,
                    "files": files, "bytes": total, "skipped": skipped, "changes": None, "undone": False}
        snap = cls(folder, manifest)
        snap.save()
        return snap

    def save(self):
        tmp = self.folder / (MANIFEST + ".tmp")
        tmp.write_text(json.dumps(self.manifest, indent=1), encoding="utf-8")
        os.replace(tmp, self.folder / MANIFEST)

    @classmethod
    def load(cls, folder):
        folder = Path(folder)
        return cls(folder, json.loads((folder / MANIFEST).read_text(encoding="utf-8")))

    # ---- after the run ---------------------------------------------------------------
    def record_changes(self) -> dict:
        """Compare the watched paths now with the snapshot."""
        before = self.manifest["files"]
        now = {}
        for root in self.manifest["roots"]:
            r = Path(root)
            if not r.exists():
                continue
            for f in _iter_files(r):
                sig = _sig(f)
                if sig is not None:
                    now[str(f)] = sig
        created = sorted(p for p in now if p not in before and p not in self.manifest["skipped"])
        deleted = sorted(p for p in before if p not in now)
        changed = sorted(p for p in before if p in now and now[p] != before[p]["sig"])
        self.manifest["changes"] = {"created": created, "changed": changed, "deleted": deleted}
        self.save()
        return self.manifest["changes"]

    @property
    def has_changes(self) -> bool:
        c = self.manifest.get("changes") or {}
        return any(c.get(k) for k in ("created", "changed", "deleted"))

    def undo(self, dry_run: bool = False) -> list:
        """Restore changed/deleted files and remove created ones. Returns a list of actions."""
        if self.manifest.get("undone"):
            raise RuntimeError("This run was already undone.")
        changes = self.manifest.get("changes") or self.record_changes()
        actions = []
        for p in changes["changed"] + changes["deleted"]:
            info = self.manifest["files"][p]
            actions.append(("restore", p))
            if not dry_run:
                Path(p).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.folder / "files" / info["blob"], p)
        trash = self.folder / "removed_by_undo"
        for p in changes["created"]:
            actions.append(("remove", p))
            if not dry_run and Path(p).exists():
                # move (not delete) files the run created, so Undo itself can be reversed by hand
                trash.mkdir(exist_ok=True)
                dest = trash / (hashlib.sha1(p.encode()).hexdigest()[:10] + "_" + Path(p).name)
                shutil.move(p, dest)
        if not dry_run:
            self.manifest["undone"] = datetime.now().isoformat(timespec="seconds")
            self.save()
        return actions

    def summary(self) -> str:
        c = self.manifest.get("changes") or {}
        return (f"{len(c.get('created', []))} created, {len(c.get('changed', []))} changed, "
                f"{len(c.get('deleted', []))} deleted")

    def original_copy(self, path) -> Path | None:
        info = self.manifest["files"].get(str(path))
        return self.folder / "files" / info["blob"] if info else None


def list_snapshots(store) -> list:
    store = Path(store)
    if not store.is_dir():
        return []
    snaps = []
    for d in sorted(store.iterdir(), reverse=True):
        if (d / MANIFEST).is_file():
            try:
                snaps.append(Snapshot.load(d))
            except Exception:  # noqa: BLE001
                continue
    return snaps


def find_for_run(store, key: str, started_iso: str | None = None, tolerance_s: float = 90):
    """Latest snapshot for a run key, or (with started_iso) the one taken at that run's start."""
    best, best_gap = None, None
    for s in list_snapshots(store):
        if s.manifest.get("key") != key:
            continue
        if started_iso is None:
            return s
        gap = abs(_ts(s.manifest["created"]) - _ts(started_iso))
        if gap <= tolerance_s and (best_gap is None or gap < best_gap):
            best, best_gap = s, gap
    return best


def _ts(iso: str) -> float:
    try:
        return datetime.fromisoformat(iso).timestamp()
    except Exception:  # noqa: BLE001
        return 0.0


def prune(store, keep: int = 30, max_age_days: int = 14, max_total_mb: int = 1024) -> int:
    """Delete old snapshots: older than max_age_days, beyond the newest `keep`, or once all of them
    together pass max_total_mb (newest are kept first)."""
    removed, total = 0, 0
    cutoff = time.time() - max_age_days * 86400
    for i, s in enumerate(list_snapshots(store)):           # newest first
        total += s.manifest.get("bytes", 0)
        too_old = _ts(s.manifest["created"]) < cutoff
        if i >= keep or too_old or total > max_total_mb * 1024 * 1024:
            shutil.rmtree(s.folder, ignore_errors=True)
            removed += 1
    return removed
