"""
PyBaFlow  -  v3.3  (Python + VBA automation hub)
=============================================
A Windows desktop automation hub for saving, editing, testing, scheduling and
running Python scripts and VBA macros (built with customtkinter).

REQUIRED : customtkinter, pandas, openpyxl, Pillow
OPTIONAL : pywin32 (VBA runs)        send2trash (recycle-bin deletes)
           pystray (system tray)
           plyer (desktop toasts)    tkinterdnd2 (drag & drop files)
           ruff / pyflakes / black   (lint + format in the editor)
Every optional package degrades gracefully - the app never crashes without it.

Script conventions (all optional)
---------------------------------
  # @param report_month: str = January -- Month to process
  # @param input_file: file            (types: str int float bool file folder)
Header params arrive as env vars  FP_PARAM_<NAME>.  argparse arguments are
detected automatically and passed on the command line.
Always available to scripts:  FP_WORKSPACE, FP_OUTPUT_DIR, FP_TRIGGER_FILE.
"""
from __future__ import annotations

# v3.3: the code now lives in the `pybaflow` package next to this file.
# This launcher keeps `python PyBaFlow.py` working exactly as before, and also
# accepts the command line:  python PyBaFlow.py run <script> --param value
import sys

from pybaflow.cli import main

if __name__ == "__main__":
    sys.exit(main())
