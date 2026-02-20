"""
Registro persistente de balance/ganancias por bot.
Cada bot actualiza su entrada al hacer session summary; el JSON se mantiene en logs/ y conserva historial.
"""

import json
import os
import threading
from datetime import datetime
from pathlib import Path

# Raíz del proyecto (src/bot/balance_log.py → src/bot → src → project_root)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
LOG_DIR = _PROJECT_ROOT / "logs"
BALANCE_FILE = LOG_DIR / "ganancias_bots.json"
ROI_FILE = _PROJECT_ROOT / "data" / "roi_baseline.json"
_HISTORY_MAX = 500
_lock = threading.Lock()


def get_roi(current_total: float) -> dict | None:
    """Calcula ROI global desde la baseline de data/roi_baseline.json.

    Devuelve dict con:
      start_date, start_balance, pnl, roi_pct
    o None si el archivo no existe o no es válido.
    """
    try:
        with open(ROI_FILE, "r", encoding="utf-8") as f:
            bl = json.load(f)
        start = float(bl.get("start_balance", 0))
        if start <= 0:
            return None
        pnl = current_total - start
        roi = (pnl / start) * 100
        return {
            "start_date":    bl.get("start_date", ""),
            "start_balance": start,
            "pnl":           round(pnl, 2),
            "roi_pct":       round(roi, 2),
        }
    except Exception:
        return None


def _read_data() -> dict:
    if not BALANCE_FILE.exists():
        return {}
    try:
        with open(BALANCE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _write_data(data: dict) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with open(BALANCE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def update_bot_balance(
    bot_id: str,
    usdc: float | None,
    total: float,
    pos_count: int,
) -> None:
    """
    Actualiza el balance registrado para un bot. Persiste en logs/ganancias_bots.json.
    - bot_id: "place_45" | "place_45_5m" | "copy_trader"
    - usdc: saldo USDC.e (None si no disponible)
    - total: USDC.e + valor posiciones
    - pos_count: número de posiciones
    """
    with _lock:
        data = _read_data()
        if bot_id not in data:
            data[bot_id] = {
                "baseline_total": None,
                "last": {},
                "history": [],
            }
        bot = data[bot_id]
        now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        entry = {
            "at": now,
            "usdc": round(usdc, 2) if usdc is not None else None,
            "total": round(total, 2),
            "pos": pos_count,
        }
        # Baseline: primera vez que vemos un total (para ganancia desde inicio)
        if bot.get("baseline_total") is None and total >= 0:
            bot["baseline_total"] = round(total, 2)
        bot["last"] = entry.copy()
        hist = bot.get("history") or []
        hist.append(entry)
        bot["history"] = hist[-_HISTORY_MAX:]
        _write_data(data)


def get_bot_balance(bot_id: str) -> dict | None:
    """Devuelve la última entrada y baseline de un bot (para leer sin modificar)."""
    with _lock:
        data = _read_data()
        return data.get(bot_id)


def get_all_balances() -> dict:
    """Devuelve todo el registro (por bot: last, baseline_total, history)."""
    with _lock:
        return _read_data()
