"""
alerts.py — Sistema de alertas asíncronas entre bots y Telegram.

Los bots escriben en data/bot_alerts.jsonl.
El telegram_bot.py lee ese fichero periódicamente y envía los mensajes pendientes.

Deduplicación: la misma alerta (mismo nivel+origen+texto normalizado) no se escribe más de
una vez por DEDUP_COOLDOWN_SECONDS para evitar spam en Telegram.
"""

import hashlib
import json
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent.parent
ALERTS_FILE   = PROJECT_ROOT / "data" / "bot_alerts.jsonl"
DEDUP_FILE    = PROJECT_ROOT / "data" / "alert_dedup.json"
MAX_ALERTS    = 500  # máximo de alertas en el fichero (rota automáticamente)
DEDUP_COOLDOWN_SECONDS = 300  # no repetir la misma alerta en Telegram antes de 5 min
DEDUP_MAX_SIGNATURES   = 100  # límite de firmas guardadas para no crecer indefinido


def _alert_signature(level: str, source: str, msg: str) -> str:
    """Firma estable para deduplicar: nivel + origen + primeros 150 chars del mensaje."""
    normal = (level + "|" + source + "|" + (msg or "")[:150]).encode("utf-8")
    return hashlib.sha256(normal).hexdigest()[:24]


def push_alert(msg: str, level: str = "info", source: str = "bot") -> None:
    """Escribe una alerta al fichero de colas. No repite la misma alerta en DEDUP_COOLDOWN_SECONDS."""
    try:
        ALERTS_FILE.parent.mkdir(exist_ok=True)
        now = time.time()
        sig = _alert_signature(level, source, msg)

        # Cooldown: no escribir si ya enviamos esta alerta hace poco
        if DEDUP_FILE.exists():
            try:
                data = json.loads(DEDUP_FILE.read_text(encoding="utf-8"))
                last = data.get("last", {})
                if sig in last and (now - last[sig]) < DEDUP_COOLDOWN_SECONDS:
                    return  # omitir para no hacer spam
                # Limitar tamaño del diccionario
                if len(last) >= DEDUP_MAX_SIGNATURES:
                    by_ts = sorted(last.items(), key=lambda x: x[1], reverse=True)
                    last = dict(by_ts[: DEDUP_MAX_SIGNATURES // 2])
            except (json.JSONDecodeError, OSError):
                last = {}
        else:
            last = {}

        last[sig] = now
        DEDUP_FILE.write_text(
            json.dumps({"last": last}, ensure_ascii=False),
            encoding="utf-8",
        )

        entry = {
            "ts": now,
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
