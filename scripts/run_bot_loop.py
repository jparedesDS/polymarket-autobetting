"""
Launcher con auto-reinicio: si el bot se cae (red, luz, crash) lo vuelve a lanzar.
Incluye cooldown y backoff para no entrar en bucle de reinicio.

Uso:
  python scripts/run_bot_loop.py place_45
  python scripts/run_bot_loop.py copy_trader
  python scripts/run_bot_loop.py telegram_bot
"""

import os
import subprocess
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(PROJECT_ROOT)
SCRIPT_DIR = os.path.join(PROJECT_ROOT, "scripts")

# Bots permitidos (nombre del .py sin extensión)
ALLOWED_BOTS = ("place_45", "copy_trader", "telegram_bot")

# Cooldown mínimo entre reinicios (segundos). Evita bucle si el bot sale al instante.
COOLDOWN_MIN = 15
# Si el bot vivió menos de esto, se considera "crash rápido" y se usa backoff
QUICK_CRASH_SEC = 60
# Si el bot vivió más de esto, se resetea el backoff
STABLE_RUN_SEC = 300
# Backoff ante crashes rápidos: [15, 30, 60, 120, 300] segundos (máx 5 min)
BACKOFF_STEPS = [15, 30, 60, 120, 300]
# Tras tantos crashes rápidos seguidos, esperar esta cantidad antes de seguir intentando
FAST_CRASHES_BEFORE_PAUSE = 5
PAUSE_AFTER_FAST_CRASHES_SEC = 600  # 10 min


def main():
    if len(sys.argv) < 2:
        print("Uso: python scripts/run_bot_loop.py <place_45|copy_trader|telegram_bot>")
        sys.exit(1)
    bot = sys.argv[1].strip().lower()
    if bot not in ALLOWED_BOTS:
        print("Bot no válido. Usar: place_45, copy_trader, telegram_bot")
        sys.exit(1)

    script_path = os.path.join(SCRIPT_DIR, bot + ".py")
    if not os.path.isfile(script_path):
        print(f"No existe {script_path}")
        sys.exit(1)

    py = sys.executable
    env = os.environ.copy()
    if bot == "telegram_bot":
        env["TELEGRAM_BOT_UNDER_RUN_ALL"] = "0"  # bajo run_bot_loop es standalone
        env["TELEGRAM_BOT_UNDER_LOOP"] = "1"     # reinicio = solo salir; el loop vuelve a lanzar (evita 2 procesos)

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
            # Backoff: más espera cada vez que crashea rápido
            wait = BACKOFF_STEPS[min(backoff_index, len(BACKOFF_STEPS) - 1)]
            backoff_index = min(backoff_index + 1, len(BACKOFF_STEPS) - 1)
            if fast_crash_count >= FAST_CRASHES_BEFORE_PAUSE:
                wait = PAUSE_AFTER_FAST_CRASHES_SEC
                print(f"[run_bot_loop] Muchos crashes rápidos ({fast_crash_count}). Pausa {wait // 60} min antes de reintentar.")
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
