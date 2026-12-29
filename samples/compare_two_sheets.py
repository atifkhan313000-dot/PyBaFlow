"""Compare two Excel files by a key column and list what changed.

Sample automation for PyBaFlow. The report has three tabs: rows only in the
old file, rows only in the new file, and rows whose values changed.
"""
# @param old_file: file -- The older Excel file
# @param new_file: file -- The newer Excel file
# @param key_column: str = ID -- Column that identifies each row (e.g. Invoice No)

import os
from pathlib import Path

import pandas as pd

old = pd.read_excel(os.environ["FP_PARAM_OLD_FILE"])
new = pd.read_excel(os.environ["FP_PARAM_NEW_FILE"])
key = os.environ.get("FP_PARAM_KEY_COLUMN", "ID")
out_dir = Path(os.environ.get("FP_OUTPUT_DIR", "."))

for name, df in (("old", old), ("new", new)):
    if key not in df.columns:
        raise SystemExit(f"Key column '{key}' is not in the {name} file. Columns: {', '.join(map(str, df.columns))}")

only_old = old[~old[key].isin(new[key])]
only_new = new[~new[key].isin(old[key])]
both = old.merge(new, on=key, suffixes=("_old", "_new"))
shared = [c for c in old.columns if c != key and c in new.columns]
changed_mask = pd.Series(False, index=both.index)
for c in shared:
    a, b = both[f"{c}_old"], both[f"{c}_new"]
    changed_mask |= ~((a == b) | (a.isna() & b.isna()))
changed = both[changed_mask]

out = out_dir / "comparison.xlsx"
with pd.ExcelWriter(out) as xw:
    only_old.to_excel(xw, sheet_name="Only in old", index=False)
    only_new.to_excel(xw, sheet_name="Only in new", index=False)
    changed.to_excel(xw, sheet_name="Changed", index=False)
print(f"Only in old: {len(only_old)}\nOnly in new: {len(only_new)}\nChanged:     {len(changed)}\nSaved -> {out}")
