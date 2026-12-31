"""Keep tests away from the real settings: point APPDATA/HOME at a temp folder before pybaflow is imported."""
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="pybaflow-tests-")
os.environ["APPDATA"] = _TMP
os.environ["HOME"] = _TMP
os.environ["USERPROFILE"] = _TMP
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
