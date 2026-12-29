"""Merge every Excel file in a folder into one sheet.

Sample automation for PyBaFlow. Each row gets a 'source_file' column so you
can see where it came from. The result is saved in PyBaFlow's output folder.
"""
# @param input_folder: folder -- Folder that holds the Excel files to merge
# @param sheet_name: str = 0 -- Sheet to read from each file (name, or 0 for the first sheet)

import os
from pathlib import Path

import pandas as pd

folder = Path(os.environ.get("FP_PARAM_INPUT_FOLDER", "."))
sheet = os.environ.get("FP_PARAM_SHEET_NAME", "0")
sheet = int(sheet) if sheet.isdigit() else sheet
out_dir = Path(os.environ.get("FP_OUTPUT_DIR", "."))

files = sorted(p for p in folder.glob("*.xls*") if not p.name.startswith("~$"))
if not files:
    raise SystemExit(f"No Excel files found in {folder}")

frames = []
for f in files:
    df = pd.read_excel(f, sheet_name=sheet)
    df.insert(0, "source_file", f.name)
    frames.append(df)
    print(f"Read {len(df):>6} rows from {f.name}")

merged = pd.concat(frames, ignore_index=True)
out = out_dir / "merged.xlsx"
merged.to_excel(out, index=False)
print(f"\nDone: {len(files)} files, {len(merged)} rows -> {out}")
