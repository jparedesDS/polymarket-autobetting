"""Lanza telegram_bot con auto-reinicio. Uso: python scripts/run/run_telegram_bot_loop.py"""
import os
import subprocess
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent
while _PROJECT_ROOT.name != "scripts":
    _PROJECT_ROOT = _PROJECT_ROOT.parent
PROJECT_ROOT = str(_PROJECT_ROOT.parent)
os.chdir(PROJECT_ROOT)
run_bot_loop = os.path.join(os.path.dirname(__file__), "run_bot_loop.py")
if __name__ == "__main__":
    sys.exit(subprocess.run([sys.executable, run_bot_loop, "telegram_bot"]).returncode)
