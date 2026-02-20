"""
Lanzador único: place_45 + copy_trader + telegram_bot.
Abre 3 ventanas PowerShell (una por bot) para ver la salida de cada uno.
También puedes lanzar los 3 a mano: en 3 terminales, python scripts/place_45.py, copy_trader.py, telegram_bot.py.
En consola (Windows): pulsar **r** ejecuta Redeem all (scripts/redeem_manual.py).

CHECKLIST:
  1. .env con TELEGRAM_BOT_TOKEN, POLYMARKET_PRIVATE_KEY, etc.
  2. cd poly-autobetting && .\\venv\\Scripts\\Activate.ps1
  3. python scripts/run_all.py  → abre 3 PowerShell con place_45, copy_trader, telegram_bot
  4. Telegram: /start → Bots → Reiniciar (reinicia ese proceso)
  5. Tecla **r** en la consola run_all → Redeem all

Uso: python scripts/run_all.py
"""

import os
import subprocess
import sys
import threading
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(PROJECT_ROOT)
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
RESTART_REQUEST_FILE = os.path.join(DATA_DIR, "restart_request.txt")

PY = sys.executable
SCRIPT_DIR = os.path.join(PROJECT_ROOT, "scripts")
REDEEM_SCRIPT = os.path.join(SCRIPT_DIR, "redeem_manual.py")


def _ps1_cmd(cwd: str, python_exe: str, script_path: str, env_extra: dict | None = None) -> list:
    """Comando para PowerShell: cd + env opcional + ejecutar script. -NoExit para que la ventana no se cierre."""
    cmd_inside = f"Set-Location -LiteralPath {repr(cwd)}; "
    if env_extra:
        for k, v in env_extra.items():
            cmd_inside += f"$env:{k}={repr(str(v))}; "
    cmd_inside += f"& {repr(python_exe)} {repr(script_path)}"
    return ["powershell", "-NoExit", "-Command", cmd_inside]


def start_process_in_window(script_name: str, env_extra: dict | None = None):
    """Lanza un bot en una ventana PowerShell nueva (Windows). Verás la salida en esa ventana."""
    script_path = os.path.join(SCRIPT_DIR, script_name + ".py")
    if os.name == "nt":
        cmd = _ps1_cmd(PROJECT_ROOT, PY, script_path, env_extra)
        return subprocess.Popen(
            cmd,
            cwd=PROJECT_ROOT,
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )
    # Linux/Mac: mismo proceso en background (sin ventana nueva)
    cmd = [PY, script_path]
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    return subprocess.Popen(
        cmd,
        cwd=PROJECT_ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def start_process(cmd: list, name: str):
    """Lanza proceso en background (sin ventana). Usado para reinicios desde run_all."""
    return subprocess.Popen(
        cmd,
        cwd=PROJECT_ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
    )


def _keyboard_redeem_thread():
    """En Windows, si la consola es interactiva: al pulsar 'r' ejecuta redeem_manual."""
    if os.name != "nt" or not sys.stdin.isatty():
        return
    try:
        import msvcrt
    except ImportError:
        return
    while True:
        time.sleep(0.25)
        try:
            if not msvcrt.kbhit():
                continue
            key = msvcrt.getch()
            if key in (b"r", b"R"):
                print("\nrun_all: Redeem all (r)… ejecutando redeem_manual.py")
                try:
                    subprocess.run(
                        [PY, REDEEM_SCRIPT],
                        cwd=PROJECT_ROOT,
                        timeout=120,
                    )
                    print("run_all: Redeem all terminado.")
                except subprocess.TimeoutExpired:
                    print("run_all: Redeem all timeout (120s).")
                except Exception as e:
                    print("run_all: Redeem all error:", e)
        except Exception:
            break


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(RESTART_REQUEST_FILE):
        try:
            os.remove(RESTART_REQUEST_FILE)
        except Exception:
            pass

    place45_proc = start_process_in_window("place_45")
    copy_proc = start_process_in_window("copy_trader")
    telegram_proc = start_process_in_window("telegram_bot", env_extra={"TELEGRAM_BOT_UNDER_RUN_ALL": "1"})

    print("run_all: 3 ventanas abiertas (place_45, copy_trader, telegram_bot). Ver la salida en cada una.")
    print("Telegram: /start -> Bots -> Reiniciar para reiniciar place_45 o copy_trader.")
    if sys.stdin.isatty() and os.name == "nt":
        th = threading.Thread(target=_keyboard_redeem_thread, daemon=True)
        th.start()
        print("Consola: pulsa **r** para ejecutar Redeem all.")

    try:
        while True:
            time.sleep(2)
            # Restart telegram_bot if its window was closed (e.g. user clicked "Restart Telegram bot")
            if telegram_proc.poll() is not None:
                telegram_proc = start_process_in_window("telegram_bot", env_extra={"TELEGRAM_BOT_UNDER_RUN_ALL": "1"})
                print("run_all: telegram_bot reiniciado (nueva ventana).")
            if not os.path.exists(RESTART_REQUEST_FILE):
                continue
            try:
                with open(RESTART_REQUEST_FILE, "r", encoding="utf-8") as f:
                    req = f.read().strip().lower()
            except Exception:
                req = ""
            try:
                os.remove(RESTART_REQUEST_FILE)
            except Exception:
                pass
            if req == "place_45":
                try:
                    place45_proc.terminate()
                    place45_proc.wait(timeout=10)
                except Exception:
                    place45_proc.kill()
                place45_proc = start_process_in_window("place_45")
                print("run_all: place_45 reiniciado (nueva ventana).")
            elif req == "copy_trader":
                try:
                    copy_proc.terminate()
                    copy_proc.wait(timeout=10)
                except Exception:
                    copy_proc.kill()
                copy_proc = start_process_in_window("copy_trader")
                print("run_all: copy_trader reiniciado (nueva ventana).")
    except KeyboardInterrupt:
        print("\nrun_all: parando todos...")
        for p in (place45_proc, copy_proc, telegram_proc):
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:
                p.kill()
        print("run_all: terminado.")


if __name__ == "__main__":
    main()
