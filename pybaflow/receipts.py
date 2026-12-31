"""Run receipts: a tamper-evident audit trail for every run (offline).

Each finished run appends one JSON line to receipts.jsonl with the SHA-256 of the
script, its parameters, the input files it was given and the output files it made.
Every receipt also stores the hash of the receipt before it, so the file forms a
chain: if anyone edits or deletes an old line, `verify()` points at the break.

Useful for accountants and auditors: "which version of the script made this
report, from which bank statement, and has the report changed since?"
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

GENESIS = "0" * 64
MAX_HASH_BYTES = 512 * 1024 * 1024          # don't hash files bigger than 512 MB


def file_digest(path) -> dict:
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return {"path": str(p), "missing": True}
    info = {"path": str(p), "size": st.st_size}
    if st.st_size <= MAX_HASH_BYTES and p.is_file():
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        info["sha256"] = h.hexdigest()
    return info


def _canonical(rec: dict) -> str:
    return json.dumps(rec, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _hash(rec: dict) -> str:
    body = {k: v for k, v in rec.items() if k != "hash"}
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def _last_hash(path: Path) -> tuple:
    """(hash of last receipt, number of receipts)."""
    if not path.exists():
        return GENESIS, 0
    last, n = GENESIS, 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                try:
                    last = json.loads(line)["hash"]
                except Exception:  # noqa: BLE001
                    last = hashlib.sha256(line.encode()).hexdigest()
                n += 1
    return last, n


def append(path, *, script_path, script: str, status: str, exit_code, args=None, params=None,
           inputs=None, outputs=None, run_id=None, source="manual", started=None) -> dict:
    """Write one receipt and return it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    prev, n = _last_hash(path)
    rec = {
        "seq": n + 1,
        "time": datetime.now().isoformat(timespec="seconds"),
        "started": started,
        "run_id": run_id,
        "script": script,
        "script_sha256": file_digest(script_path).get("sha256"),
        "status": status,
        "exit_code": exit_code,
        "source": source,
        "args": list(args or []),
        "params": dict(params or {}),
        "inputs": [p if isinstance(p, dict) else file_digest(p) for p in (inputs or [])],
        "outputs": [file_digest(p) for p in (outputs or [])],
        "prev": prev,
    }
    rec["hash"] = _hash(rec)
    with open(path, "a", encoding="utf-8") as f:
        f.write(_canonical(rec) + "\n")
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:
            pass
    return rec


def read(path, limit: int | None = None) -> list:
    path = Path(path)
    if not path.exists():
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                try:
                    out.append(json.loads(line))
                except Exception:  # noqa: BLE001
                    out.append({"corrupt": line.strip()[:200]})
    return out[-limit:] if limit else out


def verify(path) -> tuple:
    """Check the whole chain. Returns (ok, message, number_checked)."""
    recs = read(path)
    prev = GENESIS
    for i, rec in enumerate(recs, 1):
        if "corrupt" in rec:
            return False, f"Receipt #{i} is not valid JSON (the file was edited by hand).", i
        if rec.get("prev") != prev:
            return False, f"Receipt #{i} does not follow #{i - 1}: a receipt was removed or reordered.", i
        if _hash(rec) != rec.get("hash"):
            return False, f"Receipt #{i} ({rec.get('script')}, {rec.get('time')}) was changed after it was written.", i
        prev = rec["hash"]
    return True, f"All {len(recs)} receipts are intact.", len(recs)


def check_outputs(rec: dict) -> list:
    """Compare a receipt's output files with what is on disk now: [(path, 'same'|'changed'|'missing')]."""
    res = []
    for o in rec.get("outputs", []):
        now = file_digest(o["path"])
        if now.get("missing"):
            res.append((o["path"], "missing"))
        elif o.get("sha256") and now.get("sha256") != o["sha256"]:
            res.append((o["path"], "changed"))
        else:
            res.append((o["path"], "same"))
    return res


def find_by_file(path, file_path) -> list:
    """Receipts whose inputs or outputs include this file (matched by content hash first, then path)."""
    target = file_digest(file_path)
    h, p = target.get("sha256"), str(Path(file_path))
    hits = []
    for rec in read(path):
        for role in ("inputs", "outputs"):
            for f in rec.get(role, []):
                if (h and f.get("sha256") == h) or f.get("path") == p:
                    hits.append((role[:-1], rec))
    return hits
