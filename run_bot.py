#!/usr/bin/env python3
"""
Punto de entrada único para bots (solo place_45_5m y telegram).

Uso:
  python run_bot.py 5m       → place_45_5m con auto-reinicio (recomendado para toda la noche)
  python run_bot.py telegram  → telegram_bot (dashboard y alertas)
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# 5m: lanzar con loop (auto-reinicio). telegram: lanzar una vez.
SCRIPT_MAP = {
    "5m": ("scripts/bots/place_45_5m.py", True),   # (script, use_loop)
    "telegram": ("scripts/bots/telegram_bot.py", False),
}


def main():
    if len(sys.argv) < 2:
        print("Uso: python run_bot.py <5m|telegram>")
        print("  5m       -> place_45_5m con auto-reinicio (BTC 5 min)")
        print("  telegram -> telegram_bot (dashboard y alertas)")
        sys.exit(1)
    arg = sys.argv[1].strip().lower()
    entry = SCRIPT_MAP.get(arg)
    if not entry:
        print(f"Bot desconocido: '{arg}'. Usar: 5m | telegram")
        sys.exit(1)
    script_rel, use_loop = entry
    path = ROOT / script_rel
    if not path.exists():
        print(f"No encontrado: {path}")
        sys.exit(1)

    if use_loop:
        # 5m: delegar en run_bot_loop para auto-reinicio
        loop_script = ROOT / "scripts" / "run" / "run_bot_loop.py"
        if not loop_script.exists():
            print(f"No encontrado: {loop_script}")
            sys.exit(1)
        sys.exit(subprocess.run(
            [sys.executable, str(loop_script), "place_45_5m"],
            cwd=str(ROOT),
        ).returncode)
    else:
        sys.exit(subprocess.run([sys.executable, str(path)], cwd=str(ROOT)).returncode)


if __name__ == "__main__":
    main()
