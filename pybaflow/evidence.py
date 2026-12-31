"""Evidence pack: one zip that shows exactly what a run did (for audits, handover or support).

Contains the script as it is now, the run's log, its parameters, the matching
tamper-evident receipt (with SHA-256 of script, inputs and outputs), a check of
whether the outputs changed since, the Python version and installed packages.
Secrets never appear: logs are stored redacted and vault values are not included.
Input/output files themselves are NOT copied (they may be confidential); their
hashes prove which files were used.
"""
from __future__ import annotations

import json
import platform
import sys
import zipfile
from datetime import datetime
from importlib import metadata
from pathlib import Path


def build(run: dict, script_path: Path | None, receipt: dict | None, dest_dir) -> Path:
    from .receipts import check_outputs
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in run["script"])
    dest = Path(dest_dir) / f"evidence_run{run['id']}_{safe}_{stamp}.zip"
    dest.parent.mkdir(parents=True, exist_ok=True)
    pkgs = sorted(f"{d.metadata['Name']}=={d.version}" for d in metadata.distributions() if d.metadata.get("Name"))
    summary = {
        "run_id": run["id"], "script": run["script"], "status": run["status"], "exit_code": run["exit_code"],
        "started": run["started"], "duration_s": run["duration"], "source": run["source"],
        "args": json.loads(run.get("args") or "[]"), "outputs": json.loads(run.get("outputs") or "[]"),
        "python": sys.version, "platform": platform.platform(), "created": datetime.now().isoformat(timespec="seconds"),
    }
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("run.json", json.dumps(summary, indent=2, ensure_ascii=False))
        z.writestr("log_stdout.txt", run.get("stdout") or "")
        z.writestr("log_stderr.txt", run.get("stderr") or "")
        z.writestr("packages.txt", "\n".join(pkgs) + "\n")
        if script_path and Path(script_path).is_file():
            z.write(script_path, f"script/{Path(script_path).name}")
        if receipt:
            z.writestr("receipt.json", json.dumps(receipt, indent=2, ensure_ascii=False))
            z.writestr("outputs_now.json", json.dumps(
                [{"path": p, "state": s} for p, s in check_outputs(receipt)], indent=2, ensure_ascii=False))
        z.writestr("README.txt",
                   "PyBaFlow evidence pack\n\n"
                   "run.json         - what ran, when, result, arguments\n"
                   "receipt.json     - tamper-evident receipt: SHA-256 of the script, inputs and outputs\n"
                   "outputs_now.json - are the output files still identical to what the run produced?\n"
                   "script/          - the script file as it is now (compare its SHA-256 with the receipt)\n"
                   "packages.txt     - installed Python packages\n"
                   "Secrets are masked in logs; data files are not included, only their hashes.\n")
    return dest


def find_receipt(receipts_file, run_id: int, script: str, started: str | None = None):
    from .receipts import read
    recs = read(receipts_file)
    for r in reversed(recs):
        if r.get("run_id") == run_id and r.get("script") == script:
            return r
    for r in reversed(recs):
        if r.get("script") == script and started and r.get("started") == started:
            return r
    return None
