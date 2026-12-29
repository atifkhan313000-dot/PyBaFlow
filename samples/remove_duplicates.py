"""Remove duplicate rows from an Excel or CSV file.

Sample automation for PyBaFlow. Leave 'columns' empty to compare whole rows,
or list column names (comma separated) to find duplicates by those columns only.
"""
# @param input_file: file -- Excel or CSV file to clean
# @param columns: str -- Columns to compare, comma separated (empty = all columns)

import os
from pathlib import Path

import pandas as pd

src = Path(os.environ["FP_PARAM_INPUT_FILE"])
cols = [c.strip() for c in os.environ.get("FP_PARAM_COLUMNS", "").split(",") if c.strip()]
out_dir = Path(os.environ.get("FP_OUTPUT_DIR", "."))

df = pd.read_csv(src) if src.suffix.lower() == ".csv" else pd.read_excel(src)
missing = [c for c in cols if c not in df.columns]
if missing:
    raise SystemExit(f"These columns are not in the file: {', '.join(missing)}\n"
                     f"Columns found: {', '.join(map(str, df.columns))}")

clean = df.drop_duplicates(subset=cols or None)
out = out_dir / f"{src.stem}_no_duplicates.xlsx"
clean.to_excel(out, index=False)
print(f"Rows before: {len(df)}\nRows after:  {len(clean)}\nRemoved:     {len(df) - len(clean)}\nSaved -> {out}")
