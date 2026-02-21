#!/usr/bin/env python3
"""
Punto de entrada único para bots (solo place_45_5m y telegram).

Uso:
  python run_bot.py 5m       → scripts/bots/place_45_5m.py
  python run_bot.py telegram → scripts/bots/telegram_bot.py

Siempre se ejecuta desde la raíz del repo. No afecta a la velocidad ni
frecuencia de llamadas a las APIs.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

SCRIPT_MAP = {
    "5m": "scripts/bots/place_45_5m.py",
    "telegram": "scripts/bots/telegram_bot.py",
}


def main():
    if len(sys.argv) < 2:
        print("Uso: python run_bot.py <5m|telegram>")
        print("  5m       -> place_45_5m (BTC 5 min)")
        print("  telegram -> telegram_bot (dashboard y alertas)")
        sys.exit(1)
    arg = sys.argv[1].strip().lower()
    script = SCRIPT_MAP.get(arg)
    if not script:
        print(f"Bot desconocido: '{arg}'. Usar: 5m | telegram")
        sys.exit(1)
    path = ROOT / script
    if not path.exists():
        print(f"No encontrado: {path}")
        sys.exit(1)
    sys.exit(subprocess.run([sys.executable, str(path)], cwd=ROOT).returncode)


if __name__ == "__main__":
    main()
