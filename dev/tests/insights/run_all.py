"""Run every Load Insights test script; exit non-zero on any failure.

The pure tests (test_*.py here) always run; the Home Assistant layer scripts (ha/test_*.py)
run too when Home Assistant is installed, as in CI and Load Juggler's venv.
"""
import importlib.util
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
files = sorted(here.glob("test_*.py"))
if importlib.util.find_spec("homeassistant") is not None:
    files += sorted((here / "ha").glob("test_*.py"))
rc = 0
for f in files:
    print(f"=== {f.relative_to(here)} ===")
    rc |= subprocess.call([sys.executable, str(f)])
sys.exit(rc)
