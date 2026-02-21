"""Redirige a scripts/run/run_bot_loop.py. Uso: python scripts/run_bot_loop.py <place_45|copy_trader|telegram_bot>"""
import subprocess
import sys
from pathlib import Path

_root = Path(__file__).resolve().parent
_script = _root / "run" / "run_bot_loop.py"
sys.exit(subprocess.run([sys.executable, str(_script)] + sys.argv[1:]).returncode)
