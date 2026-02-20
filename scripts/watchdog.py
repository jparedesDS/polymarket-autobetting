"""
watchdog.py — Supervisor de bots. Arranca y reinicia automáticamente place_45 y place_45_5m si caen.

Uso:
    python scripts/watchdog.py                  # arranca todo (15m + 5m)
    python scripts/watchdog.py --bots 15m       # solo el bot 15m
    python scripts/watchdog.py --bots 5m        # solo el bot 5m
    python scripts/watchdog.py --bots 15m 5m    # ambos (igual que sin argumentos)

Variables .env relevantes:
    WATCHDOG_RESTART_DELAY_SECONDS=10   # espera antes de reiniciar (default: 10)
    WATCHDOG_MAX_RESTARTS=20            # máximo reinicios en 1h antes de rendirse (default: 20)
    WATCHDOG_NOTIFY_TELEGRAM=true       # enviar alerta Telegram en cada reinicio (default: true)

El watchdog escribe alertas en data/bot_alerts.jsonl para que el bot Telegram las reenvíe.
"""

import argparse
import asyncio
import json
import logging
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

from dotenv import load_dotenv
load_dotenv(PROJECT_ROOT / ".env")

LOG_DIR  = PROJECT_ROOT / "logs"
DATA_DIR = PROJECT_ROOT / "data"
LOG_DIR.mkdir(exist_ok=True)
DATA_DIR.mkdir(exist_ok=True)

ALERTS_FILE = DATA_DIR / "bot_alerts.jsonl"
PYTHON = sys.executable

RESTART_DELAY   = max(5, int(os.getenv("WATCHDOG_RESTART_DELAY_SECONDS", "10") or 10))
MAX_RESTARTS    = max(1, int(os.getenv("WATCHDOG_MAX_RESTARTS", "20") or 20))
NOTIFY_TELEGRAM = os.getenv("WATCHDOG_NOTIFY_TELEGRAM", "true").strip().lower() in ("true", "1", "yes")

BOTS = {
    "15m": {
        "script": "scripts/place_45.py",
        "pid_file": DATA_DIR / "place_45.pid",
        "log_file": LOG_DIR / f"bot_watchdog_15m_{datetime.now().strftime('%Y%m%d')}.log",
        "label": "place_45 (15m)",
    },
    "5m": {
        "script": "scripts/place_45_5m.py",
        "pid_file": DATA_DIR / "place_45_5m.pid",
        "log_file": LOG_DIR / f"bot_watchdog_5m_{datetime.now().strftime('%Y%m%d')}.log",
        "label": "place_45_5m (5m)",
    },
}

logging.basicConfig(
    format="%(asctime)s [watchdog] %(message)s",
    datefmt="%H:%M:%S",
    level=logging.INFO,
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(LOG_DIR / f"watchdog_{datetime.now().strftime('%Y%m%d')}.log",
                            encoding="utf-8"),
    ],
)
log = logging.getLogger("watchdog")

_shutdown = False


def _push_alert(msg: str, level: str = "info") -> None:
    """Escribe una alerta al fichero de alertas para que Telegram la envíe."""
    if not NOTIFY_TELEGRAM:
        return
    try:
        entry = {"ts": time.time(), "level": level, "source": "watchdog", "msg": msg, "sent": False}
        with open(ALERTS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception:
        pass


def _is_running(pid_file: Path) -> bool:
    """True si el proceso del PID guardado en pid_file sigue vivo."""
    try:
        pid = int(pid_file.read_text().strip())
        # En Windows: tasklist
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True, text=True, timeout=5,
        )
        return str(pid) in result.stdout
    except Exception:
        return False


def _start_bot(key: str) -> subprocess.Popen | None:
    cfg = BOTS[key]
    log.info("Arrancando %s...", cfg["label"])
    try:
        with open(cfg["log_file"], "a", encoding="utf-8") as lf:
            proc = subprocess.Popen(
                [PYTHON, cfg["script"]],
                stdout=lf,
                stderr=subprocess.STDOUT,
                cwd=str(PROJECT_ROOT),
            )
        log.info("%s arrancado (PID %d)", cfg["label"], proc.pid)
        _push_alert(f"▶️ {cfg['label']} arrancado (PID {proc.pid})", "info")
        return proc
    except Exception as e:
        log.error("No se pudo arrancar %s: %s", cfg["label"], e)
        _push_alert(f"❌ {cfg['label']} NO arrancó: {e}", "error")
        return None


def _supervise_bot(key: str) -> None:
    """Bucle síncrono de supervisión para un bot. Se ejecuta en su propio hilo."""
    cfg = BOTS[key]
    label = cfg["label"]
    restart_times: list[float] = []
    proc: subprocess.Popen | None = None

    proc = _start_bot(key)

    while not _shutdown:
        time.sleep(5)
        if proc is None or proc.poll() is not None:
            exit_code = proc.returncode if proc else -1
            log.warning("%s terminó (exit=%d)", label, exit_code)

            # Limpiar reinicios > 1h
            now = time.time()
            restart_times = [t for t in restart_times if now - t < 3600]

            if len(restart_times) >= MAX_RESTARTS:
                msg = (f"🚨 {label}: {MAX_RESTARTS} reinicios en 1h — watchdog se rinde. "
                       "Revisa logs manualmente.")
                log.error(msg)
                _push_alert(msg, "critical")
                break

            log.info("%s: esperando %ds antes de reiniciar (#%d en 1h)...",
                     label, RESTART_DELAY, len(restart_times) + 1)
            time.sleep(RESTART_DELAY)
            restart_times.append(time.time())
            _push_alert(f"🔄 {label} reiniciado (intento #{len(restart_times)}, exit={exit_code})", "warn")
            proc = _start_bot(key)

    if proc and proc.poll() is None:
        log.info("Watchdog cerrando — terminando %s (PID %d)...", label, proc.pid)
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def _signal_handler(sig, frame):
    global _shutdown
    log.info("Señal %s recibida — cerrando watchdog...", sig)
    _shutdown = True


def main():
    parser = argparse.ArgumentParser(description="Watchdog para place_45 y place_45_5m")
    parser.add_argument("--bots", nargs="+", choices=["15m", "5m"], default=["15m", "5m"],
                        help="Bots a supervisar (default: ambos)")
    args = parser.parse_args()

    signal.signal(signal.SIGINT,  _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    log.info("Watchdog iniciado — supervisando: %s", ", ".join(args.bots))
    log.info("Restart delay: %ds | Max reinicios/hora: %d | Alertas Telegram: %s",
             RESTART_DELAY, MAX_RESTARTS, NOTIFY_TELEGRAM)
    _push_alert(f"🐕 Watchdog arrancado — bots: {', '.join(args.bots)}", "info")

    import threading
    threads = []
    for key in args.bots:
        t = threading.Thread(target=_supervise_bot, args=(key,), daemon=True, name=f"watchdog-{key}")
        t.start()
        threads.append(t)

    try:
        for t in threads:
            t.join()
    except KeyboardInterrupt:
        _shutdown = True

    log.info("Watchdog terminado.")


if __name__ == "__main__":
    main()
