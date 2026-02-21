"""Redirige a scripts/run/run_all.py. Uso desde raíz: python scripts/run_all.py"""
import subprocess
import sys
from pathlib import Path

_root = Path(__file__).resolve().parent
_run_all = _root / "run" / "run_all.py"
sys.exit(subprocess.run([sys.executable, str(_run_all)] + sys.argv[1:]).returncode)
