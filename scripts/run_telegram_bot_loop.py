"""Lanza telegram_bot con auto-reinicio si se cae (red, luz, crash). Sin bucle infinito (cooldown + backoff)."""
import os
import subprocess
import sys
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(PROJECT_ROOT)
run_bot_loop = os.path.join(os.path.dirname(__file__), "run_bot_loop.py")
if __name__ == "__main__":
    sys.exit(subprocess.run([sys.executable, run_bot_loop, "telegram_bot"]).returncode)
