"""
Launcher con auto-reinicio: si el bot se cae lo vuelve a lanzar (cooldown + backoff).

Uso:
  python scripts/run/run_bot_loop.py place_45
  python scripts/run/run_bot_loop.py copy_trader
  python scripts/run/run_bot_loop.py telegram_bot
"""
import os
import subprocess
import sys
import time
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent
while _PROJECT_ROOT.name != "scripts":
    _PROJECT_ROOT = _PROJECT_ROOT.parent
PROJECT_ROOT = str(_PROJECT_ROOT.parent)
os.chdir(PROJECT_ROOT)
SCRIPT_DIR = os.path.join(PROJECT_ROOT, "scripts")

ALLOWED_BOTS = ("place_45", "place_45_5m", "copy_trader", "telegram_bot")
COOLDOWN_MIN = 15
QUICK_CRASH_SEC = 60
STABLE_RUN_SEC = 300
BACKOFF_STEPS = [15, 30, 60, 120, 300]
FAST_CRASHES_BEFORE_PAUSE = 5
PAUSE_AFTER_FAST_CRASHES_SEC = 600


def main():
    if len(sys.argv) < 2:
        print("Uso: python scripts/run/run_bot_loop.py <place_45|place_45_5m|copy_trader|telegram_bot>")
        sys.exit(1)
    bot = sys.argv[1].strip().lower()
    if bot not in ALLOWED_BOTS:
        print("Bot no válido. Usar: place_45, place_45_5m, copy_trader, telegram_bot")
        sys.exit(1)

    script_path = os.path.join(SCRIPT_DIR, "bots", bot + ".py")
    if not os.path.isfile(script_path):
        print(f"No existe {script_path}")
        sys.exit(1)

    py = sys.executable
    env = os.environ.copy()
    if bot == "telegram_bot":
        env["TELEGRAM_BOT_UNDER_RUN_ALL"] = "0"
        env["TELEGRAM_BOT_UNDER_LOOP"] = "1"

    backoff_index = 0
    fast_crash_count = 0
    run_count = 0

    while True:
        run_count += 1
        start = time.time()
        print(f"[run_bot_loop] Iniciando {bot} (run #{run_count}) ...")
        try:
            proc = subprocess.run(
                [py, script_path],
                cwd=PROJECT_ROOT,
                env=env,
            )
            exit_code = proc.returncode
        except Exception as e:
            print(f"[run_bot_loop] Excepción al ejecutar {bot}: {e}")
            exit_code = -1
        elapsed = time.time() - start

        if elapsed < QUICK_CRASH_SEC:
            fast_crash_count += 1
            wait = BACKOFF_STEPS[min(backoff_index, len(BACKOFF_STEPS) - 1)]
            backoff_index = min(backoff_index + 1, len(BACKOFF_STEPS) - 1)
            if fast_crash_count >= FAST_CRASHES_BEFORE_PAUSE:
                wait = PAUSE_AFTER_FAST_CRASHES_SEC
                print(f"[run_bot_loop] Muchos crashes rápidos ({fast_crash_count}). Pausa {wait // 60} min.")
                fast_crash_count = 0
                backoff_index = 0
            else:
                print(f"[run_bot_loop] {bot} salió en {elapsed:.0f}s (exit {exit_code}). Reinicio en {wait}s (backoff).")
        else:
            fast_crash_count = 0
            backoff_index = 0
            wait = COOLDOWN_MIN
            print(f"[run_bot_loop] {bot} terminó tras {elapsed:.0f}s (exit {exit_code}). Reinicio en {wait}s.")

        time.sleep(wait)


if __name__ == "__main__":
    main()
