#!/usr/bin/env python3
"""
Punto de entrada único para bots: place_45_5m y telegram.
No cambia la velocidad ni frecuencia de llamadas a APIs; solo lanza el script correcto.

Uso:
  python scripts/run/bots.py 5m
  python scripts/run/bots.py telegram
  python scripts/run/bots.py --help
"""

import os
import sys
from pathlib import Path

# Raíz del repo (este script está en scripts/run/)
ROOT = Path(__file__).resolve().parent.parent.parent
os.chdir(ROOT)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BOTS = {
    "5m": ("place_45_5m", "scripts/bots/place_45_5m.py"),
    "telegram": ("telegram_bot", "scripts/bots/telegram_bot.py"),
}


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print("Uso: python scripts/run/bots.py <5m|telegram>")
        print("  5m      — Bot BTC 5 min (place_45_5m)")
        print("  telegram — Bot Telegram (alertas, summary, Fill Stats)")
        sys.exit(0 if len(sys.argv) < 2 else 0)

    name = sys.argv[1].strip().lower()
    if name not in BOTS:
        print(f"Bot desconocido: {name}. Usar: 5m | telegram", file=sys.stderr)
        sys.exit(1)

    label, script_rel = BOTS[name]
    script_path = ROOT / script_rel.replace("/", os.sep)
    if not script_path.is_file():
        print(f"No se encuentra {script_path}", file=sys.stderr)
        sys.exit(1)

    # Lanzar el script en un proceso hijo (mismo env, cwd y rutas correctas)
    import subprocess
    cmd = [sys.executable, str(script_path)] + sys.argv[2:]
    sys.exit(subprocess.run(cmd, cwd=str(ROOT)).returncode)


if __name__ == "__main__":
    main()
