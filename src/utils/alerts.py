"""
alerts.py — Sistema de alertas asíncronas entre bots y Telegram.

Los bots escriben en data/bot_alerts.jsonl.
El telegram_bot.py lee ese fichero periódicamente y envía los mensajes pendientes.

Uso en un bot:
    from src.utils.alerts import push_alert
    push_alert("⚠️ Bail-out: UP vendido por $2.50 (3 consecutivos)", level="warn", source="place_45")

Niveles: "info", "warn", "error", "critical", "gain"
"""

import json
import os
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent.parent
ALERTS_FILE  = PROJECT_ROOT / "data" / "bot_alerts.jsonl"
MAX_ALERTS   = 500  # máximo de alertas en el fichero (rota automáticamente)


def push_alert(msg: str, level: str = "info", source: str = "bot") -> None:
    """Escribe una alerta al fichero de colas. Thread-safe (append atómico en OS moderno)."""
    try:
        ALERTS_FILE.parent.mkdir(exist_ok=True)
        entry = {
            "ts": time.time(),
            "level": level,
            "source": source,
            "msg": msg,
            "sent": False,
        }
        with open(ALERTS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def read_pending_alerts(mark_sent: bool = True) -> list[dict]:
    """Lee alertas no enviadas. Si mark_sent=True, las marca como enviadas."""
    if not ALERTS_FILE.exists():
        return []
    try:
        lines = ALERTS_FILE.read_text(encoding="utf-8").splitlines()
        entries = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                pass

        pending = [e for e in entries if not e.get("sent")]

        if mark_sent and pending:
            for e in entries:
                e["sent"] = True
            # Mantener solo las últimas MAX_ALERTS entradas para evitar fichero infinito
            entries = entries[-MAX_ALERTS:]
            ALERTS_FILE.write_text(
                "\n".join(json.dumps(e, ensure_ascii=False) for e in entries) + "\n",
                encoding="utf-8",
            )

        return pending
    except Exception:
        return []
