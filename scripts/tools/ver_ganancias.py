"""
Muestra el registro de balance/ganancias por bot (logs/ganancias_bots.json).
Uso: python scripts/tools/ver_ganancias.py
"""
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent
while _PROJECT_ROOT.name != "scripts":
    _PROJECT_ROOT = _PROJECT_ROOT.parent
PROJECT_ROOT = str(_PROJECT_ROOT.parent)
sys.path.insert(0, PROJECT_ROOT)

from src.bot.balance_log import BALANCE_FILE, get_all_balances


def main():
    data = get_all_balances()
    if not data:
        print("Aún no hay datos. Ejecuta los bots (place_45, place_45_5m, copy_trader) para que escriban en:")
        print(f"  {BALANCE_FILE}")
        return
    print(f"Registro: {BALANCE_FILE}\n")
    for bot_id in ("place_45", "place_45_5m", "copy_trader"):
        bot = data.get(bot_id)
        if not bot:
            print(f"  {bot_id}: (sin datos)")
            continue
        last = bot.get("last") or {}
        baseline = bot.get("baseline_total")
        total = last.get("total")
        usdc = last.get("usdc")
        pos = last.get("pos", 0)
        at = last.get("at", "?")
        if total is not None:
            gain = "" if baseline is None else f"  |  Ganancia desde inicio: ${total - baseline:+.2f}"
            print(f"  {bot_id}:")
            print(f"    Último: {at}")
            print(f"    USDC.e: ${usdc:.2f}" if usdc is not None else "    USDC.e: —")
            print(f"    TOTAL: ${total:.2f}  (Pos: {pos}){gain}")
            if baseline is not None:
                print(f"    Baseline (primer total): ${baseline:.2f}")
        else:
            print(f"  {bot_id}: (sin total)")
        print()
    hist_len = sum(len((data.get(b) or {}).get("history") or []) for b in data)
    if hist_len:
        print(f"  Historial total: {hist_len} entradas (máx 500 por bot)")


if __name__ == "__main__":
    main()
