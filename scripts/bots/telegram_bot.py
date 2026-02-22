"""
Telegram bot: dashboard (USDC.e, POL, positions), Bots (Restart / Pause-Resume / Parameters), Redeem all.
Requires .env with TELEGRAM_BOT_TOKEN. Optional: TELEGRAM_ALLOWED_CHAT_IDS.
Actions (Redeem all, Restart, Pause/Resume) show a message until done, then return to Summary with ✅ or ❌.
With run_all.py, Restart affects place_45 and copy_trader. See docs/TELEGRAM_BOT.md.
"""

import asyncio
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
    _ZONEINFO_AVAILABLE = True
except ImportError:
    ZoneInfo = None  # type: ignore
    _ZONEINFO_AVAILABLE = False

# Madrid in Feb = CET = UTC+1 (Windows may lack tzdata, so fallback)
MADRID_TZ = timezone(timedelta(hours=1))

# Raíz del repo y config común (paths + .env cargado una vez)
_root = Path(__file__).resolve().parent.parent.parent  # scripts/bots -> scripts -> repo
sys.path.insert(0, str(_root))
from src.config import (
    PROJECT_ROOT,
    LOG_DIR,
    DATA_DIR,
    PLACE_45_5M_P_BOTH_FILL_MODEL,
    PLACE_45_5M_KELLY_FRACTION,
    PLACE_45_5M_MAX_MARKETS,
    PLACE_45_5M_BAIL_PRICE,
    PLACE_45_5M_BAIL_BTC_PCT,
    PLACE_45_5M_MIN_BAIL_BID,
    PLACE_45_5M_REDEEM_INTERVAL_SECONDS,
    PLACE_45_5M_LOOP_INTERVAL_SECONDS,
    PLACE_45_5M_AUTO_APPROVE,
)

os.chdir(PROJECT_ROOT)

import httpx
from src.bot.fee_rate import get_fee_rate_bps, get_fee_rejection_hint
from src.polygon_rpc import get_polygon_w3
from src.utils.format_currency import format_usd, format_usd_width

# Límite hard de la API de Telegram (caracteres por mensaje)
_TG_MAX_LEN = 4096
_TG_SAFE_LEN = 4000  # margen de seguridad

def _tg_safe(text: str) -> str:
    """Trunca el texto a _TG_SAFE_LEN para no exceder el límite de Telegram."""
    if len(text) <= _TG_SAFE_LEN:
        return text
    return text[:_TG_SAFE_LEN - 30] + "\n\n_…(truncado)_"


# --- Emojis ---
E = {
    "wallet": "👛",
    "chart": "📊",
    "list": "📋",
    "bot": "🤖",
    "refresh": "🔄",
    "money": "💰",
    "market": "📈",
    "settings": "⚙️",
    "play": "▶️",
    "back": "◀️",
    "check": "✅",
    "warn": "⚠️",
    "fire": "🔥",
    "pos": "📍",
    "profit_up": "🟢",
    "profit_dn": "🔴",
    "gas": "⛽",
}

# Un solo dashboard por chat: se actualiza el mismo mensaje en lugar de enviar uno nuevo
_dashboard_message_ids: dict[int, int] = {}  # chat_id -> message_id


async def _send_or_update_dashboard(bot, chat_id: int, text: str, reply_markup) -> None:
    """Envía el dashboard o edita el mensaje existente para que no se multipliquen."""
    safe_text = _tg_safe(text)
    msg_id = _dashboard_message_ids.get(chat_id)
    if msg_id is not None:
        try:
            await bot.edit_message_text(
                chat_id=chat_id,
                message_id=msg_id,
                text=safe_text,
                reply_markup=reply_markup,
                parse_mode="Markdown",
            )
            return
        except Exception as e:
            err = str(e).lower()
            if "message to edit not found" in err or "message can't be edited" in err or "message is not modified" in err:
                pass
            else:
                log.debug("Dashboard edit failed (%s), sending new message: %s", type(e).__name__, err[:80])
            _dashboard_message_ids.pop(chat_id, None)
    msg = await bot.send_message(
        chat_id=chat_id,
        text=safe_text,
        reply_markup=reply_markup,
        parse_mode="Markdown",
    )
    _dashboard_message_ids[chat_id] = msg.message_id


async def _resend_dashboard_as_last_message(bot, chat_id: int) -> None:
    """Reenvía el dashboard como mensaje nuevo al final del chat (y borra el anterior).
    Así las alertas quedan detrás (arriba) y el menú principal siempre al final."""
    old_id = _dashboard_message_ids.get(chat_id)
    try:
        text = await build_dashboard_text_async()
    except Exception as e:
        log.exception("resend dashboard después de alerta")
        text = f"{E['chart']} **Dashboard**\n\n{E['warn']} Error: {_escape_md(str(e))}"
    safe_text = _tg_safe(text)
    if old_id is not None:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=old_id)
        except Exception as e:
            err = str(e).lower()
            if "message to delete not found" not in err and "message can't be deleted" not in err:
                log.debug("No se pudo borrar mensaje dashboard anterior: %s", err[:80])
        _dashboard_message_ids.pop(chat_id, None)
    msg = await bot.send_message(
        chat_id=chat_id,
        text=safe_text,
        reply_markup=main_keyboard(),
        parse_mode="Markdown",
    )
    _dashboard_message_ids[chat_id] = msg.message_id


# --- Config ---
DATA_API = "https://data-api.polymarket.com"
POSITIONS_URL = f"{DATA_API}/positions"
USDC_ADDRESS = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
RESTART_REQUEST_FILE = DATA_DIR / "restart_request.txt"
PAUSE_PLACE_45_FILE = DATA_DIR / "pause_place_45.txt"
PAUSE_PLACE_45_5M_FILE = DATA_DIR / "pause_place_45_5m.txt"
GRACEFUL_STOP_5M_FILE = DATA_DIR / "place_45_5m_graceful_stop.txt"
PAUSE_COPY_TRADER_FILE = DATA_DIR / "pause_copy_trader.txt"
ENV_FILE = Path(PROJECT_ROOT) / ".env"

# Presets 5m: fill bajo (≤40%) vs normal (para botones Telegram)
_5M_PRESET_LOW = {
    "PLACE_45_5M_P_BOTH_FILL_MODEL": "0.40",
    "PLACE_45_5M_KELLY_FRACTION": "0.04",
    "PLACE_45_5M_MAX_MARKETS": "2",
}
_5M_PRESET_NORMAL = {
    "PLACE_45_5M_P_BOTH_FILL_MODEL": "0.76",
    "PLACE_45_5M_KELLY_FRACTION": "0.10",
    "PLACE_45_5M_MAX_MARKETS": "4",
}


def _update_env_5m_fill_preset(preset: str) -> tuple[bool, str]:
    """Aplica preset 'low' o 'normal' en .env (P_BOTH_FILL_MODEL, KELLY_FRACTION, MAX_MARKETS). Devuelve (ok, mensaje)."""
    if preset == "low":
        values = _5M_PRESET_LOW
        label = "Fill ≤40% (conservador)"
    elif preset == "normal":
        values = _5M_PRESET_NORMAL
        label = "Fill normal"
    else:
        return False, "Preset desconocido."
    try:
        path = ENV_FILE
        if not path.exists():
            return False, ".env no encontrado."
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        keys_done = set()
        new_lines = []
        for line in lines:
            new_line = None
            for key, val in values.items():
                if line.strip().startswith(key + "="):
                    new_lines.append(f"{key}={val}")
                    keys_done.add(key)
                    new_line = True
                    break
            if new_line is None:
                new_lines.append(line)
        for key in values:
            if key not in keys_done:
                new_lines.append(f"{key}={values[key]}")
        path.write_text("\n".join(new_lines) + ("\n" if text.endswith("\n") else ""), encoding="utf-8")
        return True, f"Config aplicada: {label}. Reinicia el bot 5m para que cargue los nuevos valores."
    except Exception as e:
        log.exception("update_env_5m_preset")
        return False, str(e)


# ROI 24h baseline (resets daily at 00:00 Madrid)
ROI_BASELINE_FILE = DATA_DIR / "roi_baseline_24h.json"
# ROI general baseline: leído de data/roi_baseline.json (editable manualmente)
_ROI_GENERAL_FILE = DATA_DIR / "roi_baseline.json"
# Datos de sesión activa del bot 5m (escrito por place_45_5m.py cada ~100s)
SESSION_5M_FILE = DATA_DIR / "session_5m.json"
# Baseline de sesión gestionado por Telegram: rastrea el PID del bot para detectar
# reinicios y guardar el balance CLOB en ese momento como punto de partida.
_TG_SESSION_FILE = DATA_DIR / "tg_session_5m.json"


def _load_roi_general() -> tuple[float, str, str]:
    """Lee start_balance, start_date y opcional start_time de data/roi_baseline.json."""
    try:
        import json as _json
        with open(_ROI_GENERAL_FILE, "r", encoding="utf-8") as _f:
            _d = _json.load(_f)
        _bal  = float(_d.get("start_balance", 0))
        _date = str(_d.get("start_date", ""))
        _label = _date[8:10] + "/" + _date[5:7] + "/" + _date[:4] if len(_date) == 10 else _date
        _time = _d.get("start_time", "").strip()
        if _time:
            _label = f"{_label} {_time}"
        return (_bal, _date, _label)
    except Exception:
        return (0.0, "", "—")


ROI_GENERAL_BASELINE_USD, ROI_GENERAL_DATE, ROI_GENERAL_DATE_LABEL = _load_roi_general()


def _read_session_5m() -> dict | None:
    """Lee el último estado de sesión del bot 5m (data/session_5m.json).

    Devuelve dict con session_start_bal, clob_bal, gain_estimate, ts
    o None si el fichero no existe / está corrupto / desactualizado (>15 min).
    """
    try:
        raw = SESSION_5M_FILE.read_text(encoding="utf-8")
        data = json.loads(raw)
        if time.time() - float(data.get("ts", 0)) > 900:
            return None
        return data
    except json.JSONDecodeError as e:
        log.warning("[SESSION] session_5m.json corrupto o a medias: %s — ignorando hasta próximo guardado", str(e)[:80])
        return None
    except Exception as e:
        log.debug("[SESSION] Error leyendo session_5m.json: %s", str(e)[:80])
        return None


def _current_bot_pid() -> int | None:
    """Lee el PID actual del bot 5m desde place_45_5m.pid."""
    try:
        return int(PLACE_45_5M_PID_FILE.read_text(encoding="utf-8").strip())
    except Exception:
        return None


def _ensure_tg_session(clob_bal: float) -> float:
    """Devuelve el balance CLOB al inicio de la sesión actual.

    Rastrea el PID del bot: cuando detecta un PID nuevo (bot reiniciado) o no hay
    fichero previo, guarda clob_bal como nuevo inicio de sesión. En sesiones
    siguientes devuelve el balance guardado sin modificarlo.

    Si el fichero de sesión TG ya existe y el PID coincide, no lo sobreescribe
    aunque el balance haya cambiado (preserva el inicio original de sesión).

    Retorna clob_bal si no puede determinar el inicio (sin PID, sin conexión CLOB).
    """
    try:
        pid = _current_bot_pid()
        stored: dict = {}
        if _TG_SESSION_FILE.exists():
            try:
                stored = json.loads(_TG_SESSION_FILE.read_text(encoding="utf-8"))
            except json.JSONDecodeError as _e:
                log.warning("[TG-SESSION] tg_session_5m.json corrupto: %s — reiniciando sesión", str(_e)[:60])
                stored = {}

        stored_pid = stored.get("pid")
        start_bal  = float(stored.get("start_bal", 0.0))

        if pid and pid == stored_pid and start_bal > 0:
            return start_bal  # misma sesión — devolvemos inicio guardado (no sobreescribir)

        # PID nuevo o sin fichero → inicializar con el balance actual
        if clob_bal > 0:
            _TG_SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = _TG_SESSION_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({"pid": pid, "start_bal": clob_bal, "ts": time.time()}), encoding="utf-8")
            tmp.replace(_TG_SESSION_FILE)
            log.info("[TG-SESSION] Nueva sesión detectada (PID %s): start_bal=$%.2f", pid, clob_bal)
            return clob_bal
    except Exception as _e:
        log.debug("[TG-SESSION] error: %s", _e)

    return clob_bal  # fallback sin inicio conocido → delta será 0


# Cooldown para "Restart Telegram bot": evita bucle por updates reenviados o clics repetidos
TELEGRAM_RESTART_COOLDOWN_FILE = DATA_DIR / "telegram_restart_cooldown.txt"
TELEGRAM_RESTART_COOLDOWN_SECONDS = 45
# PID files para bots
PLACE_45_PID_FILE = DATA_DIR / "place_45.pid"
PLACE_45_5M_PID_FILE = DATA_DIR / "place_45_5m.pid"
COPY_TRADER_PID_FILE = DATA_DIR / "copy_trader.pid"
LOG_DIR.mkdir(exist_ok=True)
DATA_DIR.mkdir(exist_ok=True)
logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(message)s",
    level=logging.INFO,
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(LOG_DIR / "telegram_bot.log", encoding="utf-8"),
    ],
)
log = logging.getLogger("telegram_bot")


def _is_valid_evm_address(value: str) -> bool:
    """Basic EVM address validation (0x + 40 hex chars)."""
    if not value:
        return False
    value = value.strip()
    if len(value) != 42 or not value.startswith("0x"):
        return False
    hex_part = value[2:]
    return all(c in "0123456789abcdefABCDEF" for c in hex_part)


def get_wallet_address() -> str:
    """Trading wallet: proxy or EOA from key."""
    proxy = os.getenv("COPY_TRADER_PROXY_WALLET", "").strip() or os.getenv("POLYMARKET_PROXY_WALLET", "").strip()
    if proxy:
        if proxy in ("0xYOUR_PROXY_OR_EOA", "YOUR_PROXY_OR_EOA"):
            log.warning("COPY_TRADER_PROXY_WALLET is placeholder; falling back to EOA address.")
        elif _is_valid_evm_address(proxy):
            return proxy
        else:
            log.warning("COPY_TRADER_PROXY_WALLET is invalid (%s); falling back to EOA.", proxy[:18])
    return get_eoa_address()


def get_eoa_address() -> str:
    """EOA address from POLYMARKET_PRIVATE_KEY (what you see in MetaMask)."""
    pk = os.environ.get("POLYMARKET_PRIVATE_KEY", "").strip()
    if not pk or pk == "0xYOUR_PRIVATE_KEY_HERE":
        return ""
    try:
        from eth_account import Account
        return Account.from_key(pk).address
    except Exception:
        pass
    return ""


def get_usdc_balance(wallet: str) -> float:
    """USDC.e balance on Polygon (MetaMask)."""
    if not wallet or len(wallet) < 42:
        return -1.0
    try:
        from web3 import Web3
        w3 = get_polygon_w3(timeout=12)
        addr_hex = wallet[2:] if wallet.startswith("0x") else wallet
        data = "0x70a08231" + addr_hex.zfill(64)
        result = w3.eth.call({"to": Web3.to_checksum_address(USDC_ADDRESS), "data": data})
        return int(result.hex(), 16) / 1e6
    except Exception as e:
        log.warning("get_usdc_balance falló para %s: %s", wallet[:10] + "…", e)
        return -1.0


def get_pol_balance(wallet: str) -> float:
    """POL balance (Polygon) in MetaMask — gas."""
    if not wallet or len(wallet) < 42:
        return -1.0
    try:
        from web3 import Web3
        w3 = get_polygon_w3(timeout=12)
        bal_wei = w3.eth.get_balance(Web3.to_checksum_address(wallet))
        return int(bal_wei) / 1e18
    except Exception as e:
        log.warning("get_pol_balance falló para %s: %s", wallet[:10] + "…", e)
        return -1.0


def get_clob_balance_allowance() -> tuple[float, float]:
    """USDC balance and allowance on CLOB (Polymarket). Same API as place_45."""
    try:
        from py_clob_client.client import ClobClient
        from py_clob_client.clob_types import ApiCreds, BalanceAllowanceParams, AssetType
        pk = os.environ.get("POLYMARKET_PRIVATE_KEY", "")
        if not pk:
            return -1.0, -1.0
        client = ClobClient("https://clob.polymarket.com", chain_id=137, key=pk, signature_type=0)
        client.set_api_creds(client.derive_api_key())
        bal = client.get_balance_allowance(
            BalanceAllowanceParams(asset_type=AssetType.COLLATERAL, signature_type=0)
        )
        b = int(bal.get("balance", "0")) / 1e6
        a = int(bal.get("allowance", "0")) / 1e6
        return b, a
    except Exception as e:
        log.debug("get_clob_balance: %s", e)
        return -1.0, -1.0


async def fetch_positions(wallet: str) -> list:
    """Wallet positions from Data API."""
    if not wallet or not _is_valid_evm_address(wallet):
        log.debug("fetch_positions skipped: invalid wallet '%s'", wallet)
        return []
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(POSITIONS_URL, params={"user": wallet})
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, list) else []
    except Exception as e:
        log.debug("fetch_positions: %s", e)
        return []


def _safe_float(v, default=0.0):
    try:
        return float(v) if v is not None else default
    except (TypeError, ValueError):
        return default


def _init_clob_client():
    """CLOB client para órdenes (igual que copy_trader)."""
    from py_clob_client.client import ClobClient
    from py_clob_client.clob_types import ApiCreds
    pk = os.environ.get("POLYMARKET_PRIVATE_KEY", "")
    if not pk:
        raise ValueError("POLYMARKET_PRIVATE_KEY no está en .env")
    client = ClobClient("https://clob.polymarket.com", chain_id=137, key=pk, signature_type=0)
    api_key = os.getenv("POLYMARKET_API_KEY", "")
    api_secret = os.getenv("POLYMARKET_API_SECRET", "")
    passphrase = os.getenv("POLYMARKET_PASSPHRASE", "")
    if api_key and api_secret and passphrase:
        client.set_api_creds(ApiCreds(api_key=api_key, api_secret=api_secret, api_passphrase=passphrase))
    else:
        client.set_api_creds(client.derive_api_key())
    return client


def _sell_at_bid(client, token_id: str, shares: float, label: str) -> tuple[bool, str]:
    """Venta al mejor bid (lógica copy_trader). Devuelve (ok, mensaje)."""
    from py_clob_client.order_builder.constants import SELL
    from py_clob_client.clob_types import OrderArgs, OrderType
    try:
        book = client.get_order_book(token_id)
        if shares < 0.5:
            return False, "insufficient shares (<0.5)"
        bids = book.bids if hasattr(book, "bids") else (getattr(book, "bids", None) or [])
        if not bids:
            return False, "no bids"
        best_bid = float(bids[0].price)
        if best_bid <= 0:
            return False, "invalid bid"
        size_int = max(1, int(round(shares)))
        fee_bps = get_fee_rate_bps(token_id, client)
        order_args = OrderArgs(
            token_id=token_id,
            price=best_bid,
            size=float(size_int),
            side=SELL,
            expiration=int(time.time()) + 300,
            fee_rate_bps=fee_bps,
        )
        signed = client.create_order(order_args)
        result = client.post_order(signed, OrderType.GTD)
        oid = result.get("orderID", result.get("id", ""))
        if oid:
            log.info("Telegram SELL %s %.0f @ %.2f [%s]", label[:20], shares, best_bid, oid[:12])
            return True, f"Orden colocada @ {best_bid:.2f}"
    except Exception as e:
        msg = str(e).strip()[:120]
        if "400" in msg:
            msg = "venta rechazada (mercado/book)"
        elif "429" in msg:
            msg = "rate limit; reintentar más tarde"
        log.warning("Telegram SELL failed %s: %s", label[:20], msg)
        fee_hint = get_fee_rejection_hint(msg)
        if fee_hint:
            log.info("  → %s", fee_hint)
        return False, msg
    return False, "error desconocido"


def _escape_md(s: str) -> str:
    """Escape Markdown special chars so Telegram does not break (_, *, etc.)."""
    if not s:
        return s
    return s.replace("\\", "\\\\").replace("_", "\\_").replace("*", "\\*").replace("[", "\\[").replace("`", "\\`")


def _now_madrid() -> datetime:
    """Current time in Europe/Madrid (CET = UTC+1 in Feb)."""
    if _ZONEINFO_AVAILABLE and ZoneInfo:
        try:
            return datetime.now(ZoneInfo("Europe/Madrid"))
        except Exception:
            pass
    return datetime.now(MADRID_TZ)


def _today_madrid_str() -> str:
    """Fecha de hoy en Madrid (YYYY-MM-DD) para comparar con baseline 24h."""
    return _now_madrid().strftime("%Y-%m-%d")


def _read_roi_baseline_24h() -> tuple[float | None, str | None]:
    """Lee baseline 24h: (value, date). Si date != hoy Madrid, el baseline está obsoleto."""
    if not ROI_BASELINE_FILE.exists():
        return None, None
    try:
        data = json.loads(ROI_BASELINE_FILE.read_text(encoding="utf-8"))
        return float(data.get("value")), data.get("date")
    except Exception:
        return None, None


def _write_roi_baseline_24h(total_value: float, date_str: str) -> None:
    """Guarda baseline 24h para la fecha date_str (YYYY-MM-DD Madrid)."""
    DATA_DIR.mkdir(exist_ok=True)
    ROI_BASELINE_FILE.write_text(
        json.dumps({"value": total_value, "date": date_str}, indent=0),
        encoding="utf-8",
    )


def _ensure_roi_baseline_24h(total_value: float) -> float | None:
    """
    ROI 24h se reinicia cada día a 00:00 Madrid.
    Si estamos en un día nuevo, guarda el valor actual como baseline del día.
    Devuelve el baseline a usar para 24h (valor de hoy a 00:00) o None.
    """
    today = _today_madrid_str()
    baseline_val, baseline_date = _read_roi_baseline_24h()
    if baseline_date != today:
        if total_value >= 0:
            _write_roi_baseline_24h(total_value, today)
            log.info("ROI 24h baseline reset (00:00 Madrid): %.2f $ para %s", total_value, today)
        return total_value
    return baseline_val


def _center(line: str, width: int = 30) -> str:
    """Center a line in fixed width (monospace block)."""
    line = line.strip()
    if len(line) >= width:
        return line
    pad = (width - len(line)) // 2
    return " " * pad + line


_RE_MARKET_TIME = re.compile(r"\d{1,2}:\d{2}\s*[AP]M\s*[-–]\s*\d{1,2}:\d{2}\s*[AP]M", re.IGNORECASE)
_RE_TIMEFRAME   = re.compile(r"(btc[- _]updown[- _])?(15m|5m)", re.IGNORECASE)


def _market_label_from_title(title: str, slug: str = "") -> str:
    """Extrae 'H:MMam–H:MMam [5m|15m]' del título/slug."""
    # Detectar timeframe desde slug o título
    tf_match = _RE_TIMEFRAME.search(slug) or _RE_TIMEFRAME.search(title)
    badge = ""
    if tf_match:
        tf = tf_match.group(2).lower()   # "5m" o "15m"
        badge = f" ·{tf}"

    m = _RE_MARKET_TIME.search(title)
    if m:
        raw = m.group(0)
        raw = re.sub(r"\s*[-–]\s*", "–", raw).replace(" ", "")
        return raw + badge

    # Fallback: quitar prefijos comunes de BTC
    clean = re.sub(r"(?i)will bitcoin (go )?(up|down) (from|to) ", "", title).strip()
    return (clean[:20] or title[:20]) + badge


async def build_dashboard_text_async() -> str:
    """Dashboard por secciones: Balance · Rendimiento · Posiciones."""
    wallet = get_wallet_address()
    eoa = get_eoa_address()
    metamask_wallet = eoa if eoa else wallet

    # Paralelizar todas las fetches de red para reducir latencia del dashboard
    def _sync_balances():
        u = get_usdc_balance(metamask_wallet)
        p = get_pol_balance(metamask_wallet)
        try:
            cb = get_clob_balance_allowance()
        except Exception:
            cb = (-1.0, -1.0)
        return u, p, cb

    (_sync_result, positions) = await asyncio.gather(
        asyncio.to_thread(_sync_balances),
        fetch_positions(wallet),
    )
    usdc, pol, (clob_bal, _) = _sync_result

    # ── Cálculos de valor ─────────────────────────────────────────────────────
    total_value = 0.0
    for p in positions:
        v = _safe_float(p.get("currentValue"))
        if v <= 0:
            v = _safe_float(p.get("size")) * _safe_float(p.get("avgPrice"), 0.5)
        total_value += v

    total_balance_usd = (usdc + total_value) if usdc >= 0 else total_value

    baseline_24h = _ensure_roi_baseline_24h(total_value)
    roi_24h_pct  = None
    if baseline_24h and baseline_24h > 0 and total_value >= 0:
        roi_24h_pct = 100.0 * (total_value - baseline_24h) / baseline_24h

    roi_general_pct  = None
    roi_general_pnl  = None
    if total_balance_usd >= 0 and ROI_GENERAL_BASELINE_USD > 0:
        roi_general_pnl = total_balance_usd - ROI_GENERAL_BASELINE_USD
        roi_general_pct = 100.0 * roi_general_pnl / ROI_GENERAL_BASELINE_USD

    now_madrid = _now_madrid()
    date_str   = now_madrid.strftime("%d %b %Y")
    time_str   = now_madrid.strftime("%H:%M")

    wallet_short = (f"`{wallet[:8]}…{wallet[-6:]}`"
                    if wallet and len(wallet) > 18 else f"`{wallet}`" if wallet else "—")

    # Formato unificado y alineado (columnas legibles)
    _amt_w = 12
    _clob = clob_bal if clob_bal >= 0 else 0
    _full_total = total_value + _clob

    DIV = "━━━━━━━━━━━━━━━━━━━━━━━"
    sep = "─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─"

    # ── CABECERA ──────────────────────────────────────────────────────────────
    lines = [
        f"{E['chart']} **Dashboard**",
        f"_{_escape_md(date_str)} · {time_str} Madrid_",
        f"{E['wallet']} {wallet_short}",
        "",
    ]

    # ── BALANCE (cantidades alineadas a la derecha) ────────────────────────────
    pos_r    = format_usd_width(total_value, width=_amt_w)
    total_r  = format_usd_width(_full_total, width=_amt_w)
    clob_r   = format_usd_width(clob_bal, width=_amt_w) if clob_bal >= 0 else "—"
    _balance_lines = [
        DIV,
        f"{E['money']} **Balance** _(USDC.e)_",
        f"  Posiciones   {_escape_md(pos_r)}  _({len(positions)} pos)_",
    ]
    if clob_bal >= 0:
        _balance_lines.append(f"  CLOB         {_escape_md(clob_r)}")
    _balance_lines += [
        f"  {sep}",
        f"  **Total**    {_escape_md(total_r)}  _(pos + CLOB)_",
        "",
    ]
    lines += _balance_lines

    # ── RENDIMIENTO ───────────────────────────────────────────────────────────
    roi_lines = []

    # ROI de sesión: mismo criterio que Session Summary del bot 5m.
    # Total = CLOB + posiciones; G/P = Total actual − inicio (inicio = CLOB al arranque del bot).
    _sess = _read_session_5m()
    if _sess is not None:
        _start = float(_sess.get("session_start_bal", 0))
        _gain  = float(_sess.get("gain_estimate", 0))
    elif clob_bal > 0:
        _start = _ensure_tg_session(clob_bal)
        _gain  = 0.0
    else:
        _start = 0.0
        _gain  = 0.0

    # Total actual = CLOB + valor posiciones (como en Session Summary)
    _total_now = _clob + total_value if _clob >= 0 else total_value
    if _start > 0 and _total_now >= 0:
        _ses_pnl = _total_now - _start
        _ses_pct = 100.0 * _ses_pnl / _start
        _arr = "▲" if _ses_pnl >= 0 else "▼"
        _sgn = "+" if _ses_pnl >= 0 else ""
        _gp_label = "G/P:"
        _gain_s = f"  _(redeems {format_usd(_gain, signed=True)})_" if _gain != 0 else ""
        roi_lines.append(
            f"  {_arr} Esta sesión   "
            f"*{_gp_label} {_escape_md(format_usd(_ses_pnl, signed=True))}* ({_sgn}{_ses_pct:.1f}%){_gain_s}"
            f"\n    inicio {_escape_md(format_usd(_start))} · Total {_escape_md(format_usd(_total_now))}  _(CLOB + pos)_"
        )

    if roi_24h_pct is not None:
        arr  = "▲" if roi_24h_pct >= 0 else "▼"
        sign = "+" if roi_24h_pct >= 0 else ""
        roi_lines.append(f"  {arr} Hoy (24h)   *{sign}{roi_24h_pct:.2f}%*")
    if roi_general_pct is not None and roi_general_pnl is not None:
        arr   = "▲" if roi_general_pct >= 0 else "▼"
        sign  = "+" if roi_general_pct >= 0 else ""
        pnl_s = format_usd(roi_general_pnl, signed=True)
        roi_lines.append(
            f"  {arr} Desde {_escape_md(ROI_GENERAL_DATE_LABEL)}   "
            f"*{_escape_md(pnl_s)}* ({sign}{roi_general_pct:.1f}%)"
        )
    if roi_lines:
        lines += [DIV, f"{E['market']} **Rendimiento**"] + roi_lines + [""]

    # ── ACTIVIDAD (como en consola: órdenes, bail, one-side, redeems) ─────────
    o_ok = _sess.get("orders_placed") if _sess else None
    if _sess is not None and o_ok is not None:
        o_err = _sess.get("orders_failed", 0)
        bails = _sess.get("bail_outs", 0)
        one_side = _sess.get("one_side_retry_failed", 0)
        r_ok = _sess.get("redemptions", 0)
        r_err = _sess.get("redeem_failed", 0)
        _gain = _sess.get("gain_estimate", 0.0)
        act_lines = [
            DIV,
            f"{E['list']} **Actividad**",
            f"  Órdenes   {o_ok} ok  {o_err} err   Bail-outs: {bails}   One-side retry fail: {one_side}",
            f"  Redeems   {r_ok} ok  {r_err} err   Est. ganancia: {_escape_md(format_usd(_gain, signed=True))}",
        ]
        n_both = _sess.get("pairs_both_filled", 0) or 0
        n_one = _sess.get("pairs_one_filled", 0) or 0
        n_resolved = n_both + n_one + bails
        if n_resolved > 0:
            fill_real = min(1.0, n_both / n_resolved)
            fill_model = float(_sess.get("p_both_fill_model", 0.74) or 0.74)
            delta = fill_real - fill_model
            delta_s = f"{'+' if delta >= 0 else ''}{delta:.1%}"
            act_lines.append(f"  Fill real: {fill_real:.0%}   modelo {fill_model:.0%}   Δ{delta_s}")
        act_lines.append("")
        lines += act_lines
        # Últimos errores (máx 3) para que se vayan actualizando
        err_list = _sess.get("errors") or []
        if err_list:
            err_preview = []
            for e in err_list[-3:]:
                msg = (e.get("e") or e.get("error") or "?")[:60].strip()
                t = e.get("t") or e.get("type") or "?"
                if msg:
                    err_preview.append(f"  ⚠ {_escape_md(t)}: {_escape_md(msg)}")
            if err_preview:
                lines += [f"  **Errores** _(últimos)_"] + err_preview + [""]

    # ── PIE ───────────────────────────────────────────────────────────────────
    lines.append(f"{E['refresh']} _Actualizado {now_madrid.strftime('%H:%M:%S')}_")
    return "\n".join(lines)


_RE_SLUG_TS = re.compile(r"-(\d{8,12})$")
_RE_TITLE_TIME = re.compile(r"(\d{1,2}):(\d{2})\s*(AM|PM)", re.IGNORECASE)


def _sort_key_for_market(slug: str, title: str) -> tuple:
    """Clave de ordenación cronológica: (timeframe_prio, timestamp_unix_o_minutos)."""
    # Prioridad por timeframe: 5m antes que 15m (o viceversa — aquí cronológico global)
    tf_m = _RE_TIMEFRAME.search(slug)
    tf   = (tf_m.group(2).lower() if tf_m else "zz")  # "5m" < "15m" < "zz"

    # 1. Timestamp Unix en el slug (más fiable): e.g. btc-updown-15m-1740002700
    m = _RE_SLUG_TS.search(slug)
    if m:
        return (int(m.group(1)), tf)

    # 2. Fallback: hora de apertura del título "2:45PM–3:00PM"
    times = _RE_TITLE_TIME.findall(title)
    if times:
        h, mn, ampm = times[0]
        h, mn = int(h), int(mn)
        if ampm.upper() == "PM" and h != 12:
            h += 12
        elif ampm.upper() == "AM" and h == 12:
            h = 0
        return (h * 60 + mn, tf)

    return (0, tf)


def _group_positions_by_market(positions: list) -> list[tuple[str, str, list[tuple[dict, int]]]]:
    """Agrupa posiciones por conditionId, ordenadas cronológicamente por hora de mercado."""
    by_cid: dict[str, list[tuple[dict, int]]] = {}
    for i, p in enumerate(positions):
        cid = p.get("conditionId") or p.get("condition_id") or ""
        if not cid:
            cid = f"_single_{i}"
        if cid not in by_cid:
            by_cid[cid] = []
        by_cid[cid].append((p, i))
    out = []
    for cid, group in by_cid.items():
        p0    = group[0][0]
        title = (p0.get("title") or p0.get("slug") or "?")[:50].strip()
        slug  = (p0.get("slug")  or p0.get("market") or "").lower()
        out.append((title, slug, group))
    # Ordenar por hora de inicio del mercado
    out.sort(key=lambda x: _sort_key_for_market(x[1], x[0]))
    return out


async def build_positions_text_async(positions: list | None = None) -> str:
    """Posiciones agrupadas por mercado, etiqueta de hora como en consola."""
    if positions is None:
        wallet = get_wallet_address()
        positions = await fetch_positions(wallet)
    if not positions:
        wallet = get_wallet_address()
        wallet_short = f"{wallet[:8]}…{wallet[-6:]}" if wallet and len(wallet) > 18 else (wallet or "—")
        return (
            f"{E['list']} **Posiciones**\n\n"
            f"{E['warn']} Sin posiciones abiertas.\n"
            f"Wallet: `{wallet_short}`\n"
            "_Tip: comprueba COPY\\_TRADER\\_PROXY\\_WALLET en .env_"
        )

    groups      = _group_positions_by_market(positions[:40])
    total_all   = 0.0
    group_data  = []

    for title, slug, group in groups:
        label       = _market_label_from_title(title, slug)
        total_value = 0.0
        total_cost  = 0.0
        legs        = []
        for p, _ in group:
            v = _safe_float(p.get("currentValue"))
            if v <= 0:
                v = _safe_float(p.get("size")) * _safe_float(p.get("avgPrice"), 0.5)
            pnl = _safe_float(p.get("cashPnl"))
            total_value += v
            total_cost  += v - pnl
            size    = _safe_float(p.get("size"), 0)
            outcome = (p.get("outcome") or p.get("side") or "?").upper()[:2]
            avg     = _safe_float(p.get("avgPrice"))
            avg_s   = f"@{avg:.2f}" if avg > 0 else ""
            legs.append(f"{outcome} {size:.0f}{avg_s}")
        roi_pct   = (100.0 * (total_value - total_cost) / total_cost) if total_cost > 0 else 0.0
        total_all += total_value
        group_data.append((label, total_value, roi_pct, legs))

    DIV = "━━━━━━━━━━━━━━━━━━━━━━━"
    lines = [
        f"{E['list']} **Posiciones** · {len(groups)} mercados · ${total_all:,.2f}",
        DIV,
    ]
    for label, val, roi, legs in group_data:
        emoji   = E["profit_up"] if roi >= 0 else E["profit_dn"]
        sign    = "+" if roi >= 0 else ""
        val_s   = f"${val:,.2f}"
        roi_s   = f"{sign}{roi:.1f}%"
        leg_str = "  ·  ".join(legs)
        lines.append(f"{emoji}  *{label}*   {val_s}  ({roi_s})")
        lines.append(f"     {leg_str} sh")
        lines.append("")

    if len(positions) > 40:
        lines.append(f"_+{len(positions) - 40} posiciones más_")
    return "\n".join(lines)


def positions_keyboard(positions: list):
    """Teclado: una fila por mercado con botones SELL por cada outcome (UP/DN)."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    groups = _group_positions_by_market(positions[:40])
    rows = []
    for _, _slug, group in groups:
        btns = []
        for p, idx in group:
            outcome = (p.get("outcome") or p.get("side") or "?")
            size = _safe_float(p.get("size"), 0)
            if isinstance(outcome, str) and outcome.upper() in ("YES", "UP", "LONG"):
                label = f"🟩 SELL UP ({size:.0f})"
            elif isinstance(outcome, str) and outcome.upper() in ("NO", "DOWN", "SHORT"):
                label = f"🟥 SELL DN ({size:.0f})"
            else:
                label = f"💸 SELL {size:.0f} sh"
            btns.append(InlineKeyboardButton(label, callback_data=f"sellpos_{idx}"))
        rows.append(btns)
    rows.append([InlineKeyboardButton(f"{E['back']} Back", callback_data="back")])
    return InlineKeyboardMarkup(rows)


def get_place_45_params() -> str:
    """Parámetros actuales de place_45 (BTC 15m) desde .env."""
    def e(k, d): return os.getenv(k, d)
    lines = [
        f"🤖 place_45  —  BTC 15 min  ⚙️",
        "",
        f"💰 Kelly fraction : {e('PLACE_45_KELLY_FRACTION','0.15')}",
        f"📈 Max mercados   : {e('PLACE_45_MAX_MARKETS_EXPOSURE','2')}",
        f"🎯 Precio entrada : 0.45",
        f"🛡 Bail price     : {e('PLACE_45_BAIL_PRICE','0.68')}",
        f"📡 Bail BTC %     : {e('PLACE_45_BAIL_BTC_PCT','0.3')} %",
        f"📊 Min bail bid   : {e('PLACE_45_MIN_BAIL_BID','0.04')}",
        f"🔄 Redeem int.    : {e('PLACE_45_REDEEM_INTERVAL_SECONDS','60')} s",
        f"⏱ Loop interval  : {e('PLACE_45_LOOP_INTERVAL_SECONDS','0.25')} s",
        f"✅ Auto-approve   : {e('PLACE_45_AUTO_APPROVE','false')}",
        "",
        "_Variables: PLACE_45_* en .env_",
    ]
    return "\n".join(lines)


def get_place_45_5m_params() -> str:
    """Parámetros actuales de place_45_5m (BTC 5m); P_BOTH_FILL, Kelly y Max mercados desde .env para reflejar presets."""
    def e(k: str, default: str) -> str:
        return os.getenv(k, default)
    p_fill = e("PLACE_45_5M_P_BOTH_FILL_MODEL", str(PLACE_45_5M_P_BOTH_FILL_MODEL))
    kelly = e("PLACE_45_5M_KELLY_FRACTION", str(PLACE_45_5M_KELLY_FRACTION))
    max_m = e("PLACE_45_5M_MAX_MARKETS", str(PLACE_45_5M_MAX_MARKETS))
    lines = [
        "🤖 place_45_5m  —  BTC 5 min  ⚙️",
        "",
        f"📊 P both fill    : {p_fill}",
        f"💰 Kelly fraction : {kelly}",
        f"📈 Max mercados   : {max_m}",
        "🎯 Precio entrada : 0.45",
        f"🛡 Bail price     : {PLACE_45_5M_BAIL_PRICE}",
        f"📡 Bail BTC %     : {PLACE_45_5M_BAIL_BTC_PCT} %",
        f"📊 Min bail bid   : {PLACE_45_5M_MIN_BAIL_BID}",
        f"🔄 Redeem int.    : {PLACE_45_5M_REDEEM_INTERVAL_SECONDS} s",
        f"⏱ Loop interval  : {PLACE_45_5M_LOOP_INTERVAL_SECONDS} s",
        f"✅ Auto-approve   : {str(PLACE_45_5M_AUTO_APPROVE).lower()}",
        "",
        "_Config: PLACE_45_5M_* en .env. Usa los botones para preset Fill ≤40% o normal._",
    ]
    return "\n".join(lines)


def get_copy_trader_params() -> str:
    """Current copy_trader parameters from .env."""
    def env(key: str, default: str) -> str:
        return os.getenv(key, default)

    lines = [
        f"{E['bot']} **copy_trader** {E['settings']} — Parameters",
        "",
        f"{E['money']} COPY_SIZE_USD: {env('COPY_TRADER_COPY_SIZE_USD', '15.0')}",
        f"COPY_PCT: {env('COPY_TRADER_PCT', '65')} %",
        f"MAX_USD_PER_MARKET: {env('COPY_TRADER_MAX_USD_PER_MARKET', '30')}",
        f"MAX_BUYS_PER_MARKET: {env('COPY_TRADER_MAX_BUYS_PER_MARKET', '2')}",
        f"{E['refresh']} FETCH_INTERVAL: {env('COPY_TRADER_FETCH_INTERVAL', '0.5')} s",
        f"REDEEM_INTERVAL: {env('COPY_TRADER_REDEEM_INTERVAL_SECONDS', '900')} s",
        f"PREVIEW_MODE: {env('COPY_TRADER_PREVIEW_MODE', 'false')}",
        f"ACTIVITY_LIMIT: {env('COPY_TRADER_ACTIVITY_LIMIT', '200')}",
        "",
        f"_Variables in .env (COPY_TRADER_*)_",
    ]
    return "\n".join(lines)


# --- Teclados ---
def main_keyboard():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"{E['chart']} Summary", callback_data="act"), InlineKeyboardButton(f"{E['list']} Pos", callback_data="pos")],
        [InlineKeyboardButton(f"{E['bot']} Bots", callback_data="bots"), InlineKeyboardButton(f"{E['money']} Redeem", callback_data="redeem_menu")],
        [InlineKeyboardButton(f"{E['settings']} Calibration", callback_data="calibration")],
    ])


def calibration_keyboard():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 Fill Stats (log)", callback_data="calib_fill_stats")],
        [InlineKeyboardButton("📆 Backtest 30d  (mensual)", callback_data="calib_bt_30d")],
        [InlineKeyboardButton("🔔 Backtest 14d  (cambio Polymarket)", callback_data="calib_bt_14d")],
        [InlineKeyboardButton("🚨 Backtest 7d   (>3 bails)", callback_data="calib_bt_7d")],
        [InlineKeyboardButton(f"{E['back']} Back", callback_data="back")],
    ])


def build_calibration_text() -> str:
    kelly   = os.getenv("PLACE_45_KELLY_FRACTION",      "0.15")
    bail    = os.getenv("PLACE_45_BAIL_PRICE",           "0.68")
    p_fill  = os.getenv("PLACE_45_P_BOTH_FILL_MODEL",   "0.82")
    kelly5m = os.getenv("PLACE_45_5M_KELLY_FRACTION",   "0.10")
    lines = [
        f"{E['settings']} **Calibration — Kelly & Fill Rate**",
        "",
        "Cuando recalibrar:",
        f"  📅 *Cada semana (30s)*: Pulsa Fill Stats → ver fill rate real vs modelo en el log.",
        f"  📆 *Cada mes*: Backtest 30d.",
        f"  🔔 *Tras cambio en Polymarket*: Backtest 14d.",
        f"  🚨 *Tras racha mala (>3 bails)*: Backtest 7d.",
        "",
        "Modelo actual (.env):",
        f"  Kelly 15m: `{kelly}` | Kelly 5m: `{kelly5m}`",
        f"  Bail price: `{bail}` | p\\_fill model: `{p_fill}`",
        "",
        "_El backtest tarda ~30-60s. El resultado se muestra aqui._",
    ]
    return "\n".join(lines)


def _read_fill_stats_from_log() -> str:
    """Lee Fill Stats desde log 5m (bot_5m_YYYYMMDD.log) y/o 15m (place_45.log)."""
    today = datetime.now().strftime("%Y%m%d")
    bot_5m_log = LOG_DIR / f"bot_5m_{today}.log"
    place_45_log = LOG_DIR / "place_45.log"

    _TAIL_BYTES = 6000   # solo cola del log (evita leer archivos enormes y ralentizar)
    _MAX_FILL_LINES = 10  # últimas N líneas relevantes

    def _read_one_log(log_path: Path, is_5m: bool) -> list[str]:
        if not log_path.exists():
            return []
        try:
            with open(log_path, encoding="utf-8", errors="replace") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - _TAIL_BYTES))
                tail = f.read()
        except Exception:
            return []
        lines = tail.splitlines()
        if is_5m:
            fill_lines = [l for l in lines if "SESSION SUMMARY [5m]" in l or "FILL_SUMMARY" in l
                          or "Fill real:" in l or "PAR COMPLETO" in l or "SINGLE LEG" in l or "BAIL-OUT" in l
                          or "[REDEEM]" in l or "Rendimiento" in l or "Entrados:" in l]
        else:
            fill_lines = [l for l in lines if "FILL STATS" in l or "FILL_SUMMARY" in l
                          or "PAR COMPLETO" in l or "SINGLE LEG" in l or "BAIL-OUT" in l]
        return fill_lines[-_MAX_FILL_LINES:] if fill_lines else []

    def _format_section(label: str, log_name: str, fill_lines: list) -> str:
        if not fill_lines:
            return ""
        result = [f"{E['list']} **{label}** ({log_name})", ""]
        for l in fill_lines:
            parts = l.split("] ", 1)
            msg = parts[-1].strip() if len(parts) > 1 else l.strip()
            # quitar códigos ANSI para Telegram
            if "\x1b[" in msg or "\033[" in msg:
                msg = re.sub(r"\033\[[0-9;]*m", "", msg)
            result.append(f"`{msg[:120]}`")
        return "\n".join(result)

    sections = []
    fill_5m = _read_one_log(bot_5m_log, is_5m=True)
    if fill_5m:
        sections.append(_format_section("Fill Stats 5m", bot_5m_log.name, fill_5m))
    fill_15m = _read_one_log(place_45_log, is_5m=False)
    if fill_15m:
        sections.append(_format_section("Fill Stats 15m", "place_45.log", fill_15m))

    if not sections:
        return (
            f"{E['warn']} No hay Fill Stats en los logs recientes.\n\n"
            f"• 5m: `logs/bot_5m_{today}.log`\n"
            "• 15m: `logs/place_45.log`\n\n"
            "El bot 5m debe haber cerrado al menos 1 mercado para ver datos."
        )
    return "\n\n".join(sections)


def _is_bot_running(pid_file: Path) -> bool:
    """Devuelve True si el proceso del bot está vivo (comprueba PID file + señal 0)."""
    if not pid_file.exists():
        return False
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        os.kill(pid, 0)
        return True
    except (ValueError, ProcessLookupError, OSError):
        return False


def _bot_status_icon(pid_file: Path, pause_file: Path) -> str:
    if pause_file.exists():
        return "⏸"
    return "🟢" if _is_bot_running(pid_file) else "🔴"


def bots_keyboard():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    s15 = _bot_status_icon(PLACE_45_PID_FILE, PAUSE_PLACE_45_FILE)
    s5m = _bot_status_icon(PLACE_45_5M_PID_FILE, PAUSE_PLACE_45_5M_FILE)
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"{s15}  BTC 15m  (place_45)", callback_data="bot_15m")],
        [InlineKeyboardButton(f"{s5m}  BTC 5m   (place_45_5m)", callback_data="bot_5m")],
        [InlineKeyboardButton(f"{E['back']} Back", callback_data="back")],
    ])


def bot_15m_keyboard():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    running = _is_bot_running(PLACE_45_PID_FILE)
    paused  = PAUSE_PLACE_45_FILE.exists()
    rows = []
    if not running:
        rows.append([InlineKeyboardButton("▶️ Iniciar", callback_data="start_15m")])
    rows.append([
        InlineKeyboardButton("🔄 Reiniciar", callback_data="restart_15m"),
        InlineKeyboardButton("⏸ Pausar" if not paused else "▶️ Reanudar",
                             callback_data="pause_15m" if not paused else "resume_15m"),
    ])
    rows.append([InlineKeyboardButton("⚙️ Parámetros", callback_data="params_15m")])
    rows.append([InlineKeyboardButton(f"{E['back']} Bots", callback_data="bots")])
    return InlineKeyboardMarkup(rows)


def bot_5m_keyboard():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    running = _is_bot_running(PLACE_45_5M_PID_FILE)
    paused  = PAUSE_PLACE_45_5M_FILE.exists()
    rows = []
    if not running:
        rows.append([InlineKeyboardButton("▶️ Iniciar", callback_data="start_5m")])
    rows.append([
        InlineKeyboardButton("🔄 Reiniciar", callback_data="restart_5m"),
        InlineKeyboardButton("⏸ Pausar" if not paused else "▶️ Reanudar",
                             callback_data="pause_5m" if not paused else "resume_5m"),
    ])
    rows.append([InlineKeyboardButton("🛑 Parada segura", callback_data="graceful_stop_5m")])
    rows.append([InlineKeyboardButton("⚙️ Parámetros", callback_data="params_5m")])
    rows.append([
        InlineKeyboardButton("📉 Fill ≤40%", callback_data="config_5m_fill_low"),
        InlineKeyboardButton("📈 Fill normal", callback_data="config_5m_fill_normal"),
    ])
    rows.append([InlineKeyboardButton(f"{E['back']} Bots", callback_data="bots")])
    return InlineKeyboardMarkup(rows)


def redeem_submenu_keyboard():
    """Dentro de Redeem: Relayer (gasless) u Onchain (pagas gas POL)."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⛽ Relayer", callback_data="redeem_relayer"), InlineKeyboardButton("🔗 Onchain", callback_data="redeem_onchain")],
        [InlineKeyboardButton(f"{E['back']} Back", callback_data="bots")],
    ])


def _restart_script_by_pid(script_name: str, pid_file: Path, script_path: str) -> tuple[bool, str]:
    """If running standalone: kill process from pid_file (if any), spawn new process. Return (ok, msg)."""
    try:
        if pid_file.exists():
            try:
                pid = int(pid_file.read_text(encoding="utf-8").strip())
                os.kill(pid, signal.SIGTERM)
                time.sleep(0.5)
            except (ValueError, ProcessLookupError, OSError) as e:
                log.debug("Kill %s: %s", script_name, e)
        env = os.environ.copy()
        subprocess.Popen(
            [sys.executable, script_path],
            cwd=PROJECT_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        )
        return True, f"{script_name} restarted."
    except Exception as e:
        log.warning("Restart %s: %s", script_name, e)
        return False, str(e)





def _is_chat_allowed(update) -> bool:
    """Check TELEGRAM_ALLOWED_CHAT_IDS (empty = allow all)."""
    chat_id = update.effective_chat.id if update.effective_chat else None
    allowed = os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "").strip()
    if not allowed or chat_id is None:
        return True
    allowed_ids = [x.strip() for x in allowed.split(",") if x.strip()]
    return str(chat_id) in allowed_ids


async def start(update, context):
    if not _is_chat_allowed(update):
        await update.message.reply_text(f"{E['warn']} Not authorized.")
        return
    try:
        text = await build_dashboard_text_async()
    except Exception as e:
        log.exception("dashboard on start")
        text = f"{E['chart']} **Poly-autobetting**\n\n{E['warn']} Error: {_escape_md(str(e))}"
    chat_id = update.effective_chat.id if update.effective_chat else None
    had_dashboard = chat_id in _dashboard_message_ids if chat_id is not None else False
    if chat_id is not None:
        await _send_or_update_dashboard(context.bot, chat_id, text, main_keyboard())
    else:
        await update.message.reply_text(_tg_safe(text), reply_markup=main_keyboard(), parse_mode="Markdown")
    # Mostrar chat_id solo la primera vez (cuando no había mensaje de dashboard guardado)
    if chat_id is not None and not had_dashboard:
        await update.message.reply_text(
            f"📌 Tu chat_id (para alertas en .env):\nTELEGRAM_ALLOWED_CHAT_IDS={chat_id}",
            parse_mode=None,
        )


async def cmd_summary(update, context):
    if not _is_chat_allowed(update):
        await update.message.reply_text(f"{E['warn']} Not authorized.")
        return
    try:
        text = await build_dashboard_text_async()
    except Exception as e:
        log.exception("dashboard /summary")
        text = f"{E['chart']} **Poly-autobetting**\n\n{E['warn']} Error: {_escape_md(str(e))}"
    chat_id = update.effective_chat.id if update.effective_chat else None
    if chat_id is not None:
        await _send_or_update_dashboard(context.bot, chat_id, text, main_keyboard())
    else:
        await update.message.reply_text(_tg_safe(text), reply_markup=main_keyboard(), parse_mode="Markdown")


async def cmd_pos(update, context):
    if not _is_chat_allowed(update):
        await update.message.reply_text(f"{E['warn']} Not authorized.")
        return
    try:
        wallet = get_wallet_address()
        positions = await fetch_positions(wallet)
        text = await build_positions_text_async(positions)
        reply_markup = positions_keyboard(positions) if positions else main_keyboard()
    except Exception as e:
        log.exception("positions /pos")
        text = f"{E['warn']} Error: {e}"
        reply_markup = main_keyboard()
    await update.message.reply_text(_tg_safe(text), reply_markup=reply_markup, parse_mode=None)


async def cmd_bots(update, context):
    if not _is_chat_allowed(update):
        await update.message.reply_text(f"{E['warn']} Not authorized.")
        return
    await update.message.reply_text(
        text=f"{E['bot']} **Bots**\n\n{E['fire']} Choose a bot:",
        reply_markup=bots_keyboard(),
        parse_mode="Markdown",
    )


async def cmd_redeem(update, context):
    if not _is_chat_allowed(update):
        await update.message.reply_text(f"{E['warn']} Not authorized.")
        return
    await update.message.reply_text(
        text=f"{E['money']} **Redeem**\n\nChoose method:\n• **Relayer**: gasless (same as place 45).\n• **Onchain**: pays gas in POL.",
        reply_markup=redeem_submenu_keyboard(),
        parse_mode="Markdown",
    )


async def cmd_calibration(update, context):
    if not _is_chat_allowed(update):
        await update.message.reply_text(f"{E['warn']} Not authorized.")
        return
    await update.message.reply_text(
        text=build_calibration_text(),
        reply_markup=calibration_keyboard(),
        parse_mode="Markdown",
    )


async def cmd_help(update, context):
    if not _is_chat_allowed(update):
        await update.message.reply_text(f"{E['warn']} Not authorized.")
        return
    text = (
        "🤖 **Poly-autobetting Bot**\n\n"
        "Commands:\n"
        "• /start — open dashboard\n"
        "• /summary — refresh dashboard\n"
        "• /pos — view positions\n"
        "• /bots — bots menu\n"
        "• /redeem — redeem menu\n"
        "• /calibration — Kelly calibration menu\n"
        "• /help — help\n\n"
        "Tip: you can also use inline buttons for everything."
    )
    await update.message.reply_text(text, reply_markup=main_keyboard(), parse_mode="Markdown")


async def button(update, context):
    from telegram import Update
    from telegram.error import BadRequest
    query = update.callback_query
    try:
        await query.answer()
    except BadRequest as e:
        if "too old" in str(e).lower() or "invalid" in str(e).lower():
            return
        raise

    data = query.data or ""
    if data == "act":
        try:
            text = await build_dashboard_text_async()
        except Exception as e:
            log.exception("dashboard")
            text = f"{E['warn']} Error: {_escape_md(str(e))}"
        await query.edit_message_text(text=text, reply_markup=main_keyboard(), parse_mode="Markdown")
        _dashboard_message_ids[query.message.chat.id] = query.message.message_id
        return

    if data == "pos":
        try:
            wallet = get_wallet_address()
            positions = await fetch_positions(wallet)
            text = await build_positions_text_async(positions)
            reply_markup = positions_keyboard(positions) if positions else main_keyboard()
        except Exception as e:
            log.exception("positions")
            text = f"{E['warn']} Error: {e}"
            reply_markup = main_keyboard()
        try:
            await query.edit_message_text(text=text, reply_markup=reply_markup, parse_mode=None)
        except BadRequest as e:
            if "not modified" not in str(e).lower():
                raise
        return

    if data.startswith("sellpos_"):
        try:
            idx_str = data.replace("sellpos_", "").strip()
            idx = int(idx_str)
        except ValueError:
            await query.answer("Invalid position", show_alert=True)
            return
        await query.answer()
        wallet = get_wallet_address()
        positions = await fetch_positions(wallet)
        if idx < 0 or idx >= len(positions):
            await query.edit_message_text(
                text=f"{E['warn']} Position #{idx + 1} not found.",
                reply_markup=main_keyboard(),
                parse_mode=None,
            )
            return
        p = positions[idx]
        asset_id = str(p.get("assetId") or p.get("asset") or "").strip()
        size = _safe_float(p.get("size"), 0)
        slug = (p.get("title") or p.get("slug") or "?")[:30]
        if not asset_id or size < 0.5:
            await query.edit_message_text(
                text=f"{E['warn']} Cannot sell: invalid asset or size.",
                reply_markup=main_keyboard(),
                parse_mode=None,
            )
            return
        await query.edit_message_text(
            text=f"{E['refresh']} Selling #{idx + 1} {slug}…",
            reply_markup=positions_keyboard(positions),
            parse_mode=None,
        )
        try:
            client = _init_clob_client()
            ok, msg = await asyncio.to_thread(_sell_at_bid, client, asset_id, size, slug)
        except Exception as e:
            ok, msg = False, str(e)[:100]
        if ok:
            try:
                positions = await fetch_positions(wallet)
                text = await build_positions_text_async(positions)
                reply_markup = positions_keyboard(positions) if positions else main_keyboard()
            except Exception:
                text = f"{E['check']} SELL OK.\n\n{msg}"
                reply_markup = main_keyboard()
            await query.edit_message_text(text=f"{E['check']} SELL OK\n\n{msg}\n\n{text}", reply_markup=reply_markup, parse_mode=None)
        else:
            from telegram import InlineKeyboardButton, InlineKeyboardMarkup
            await query.edit_message_text(
                text=f"{E['warn']} **SELL failed**\n\n{_escape_md(msg)}\n\n{E['list']} Tap Back to see positions again.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{E['back']} Back", callback_data="pos")]]),
                parse_mode="Markdown",
            )
        return

    if data == "bots":
        s15 = _bot_status_icon(PLACE_45_PID_FILE, PAUSE_PLACE_45_FILE)
        s5m = _bot_status_icon(PLACE_45_5M_PID_FILE, PAUSE_PLACE_45_5M_FILE)
        await query.edit_message_text(
            text=(
                f"{E['bot']} **Bots**\n\n"
                f"{s15} **BTC 15m** — place\\_45\n"
                f"{s5m} **BTC 5m**  — place\\_45\\_5m\n\n"
                "_Selecciona un bot para controlarlo individualmente._"
            ),
            reply_markup=bots_keyboard(),
            parse_mode="Markdown",
        )
        return

    if data == "back":
        try:
            text = await build_dashboard_text_async()
        except Exception as e:
            log.exception("dashboard on back")
            text = f"{E['chart']} **Poly-autobetting**\n\n{E['warn']} Error: {_escape_md(str(e))}"
        await query.edit_message_text(text=text, reply_markup=main_keyboard(), parse_mode="Markdown")
        _dashboard_message_ids[query.message.chat.id] = query.message.message_id
        return

    if data in ("bot_15m", "bot_place45"):
        status = _bot_status_icon(PLACE_45_PID_FILE, PAUSE_PLACE_45_FILE)
        paused = PAUSE_PLACE_45_FILE.exists()
        running = _is_bot_running(PLACE_45_PID_FILE)
        estado = "⏸ Pausado" if paused else ("🟢 Activo" if running else "🔴 Detenido")
        await query.edit_message_text(
            text=(
                f"🤖 **place\\_45  —  BTC 15 min**\n\n"
                f"Estado: **{estado}**\n\n"
                "_Controla el bot individualmente._"
            ),
            reply_markup=bot_15m_keyboard(),
            parse_mode="Markdown",
        )
        return

    if data == "bot_5m":
        status = _bot_status_icon(PLACE_45_5M_PID_FILE, PAUSE_PLACE_45_5M_FILE)
        paused = PAUSE_PLACE_45_5M_FILE.exists()
        running = _is_bot_running(PLACE_45_5M_PID_FILE)
        estado = "⏸ Pausado" if paused else ("🟢 Activo" if running else "🔴 Detenido")
        await query.edit_message_text(
            text=(
                f"🤖 **place\\_45\\_5m  —  BTC 5 min**\n\n"
                f"Estado: **{estado}**\n\n"
                "_Controla el bot individualmente._"
            ),
            reply_markup=bot_5m_keyboard(),
            parse_mode="Markdown",
        )
        return

    if data == "restart_telegram":
        # Cooldown: evita bucle si Telegram reenvía el callback al nuevo proceso o el usuario repite clic
        now_ts = time.time()
        try:
            if TELEGRAM_RESTART_COOLDOWN_FILE.exists():
                t = float(TELEGRAM_RESTART_COOLDOWN_FILE.read_text(encoding="utf-8").strip())
                if (now_ts - t) < TELEGRAM_RESTART_COOLDOWN_SECONDS:
                    wait = int(TELEGRAM_RESTART_COOLDOWN_SECONDS - (now_ts - t))
                    await query.answer(
                        f"{E['warn']} Please wait {wait} s before restarting again.",
                        show_alert=True,
                    )
                    return
        except Exception:
            pass

        await query.answer(f"{E['refresh']} Restarting Telegram bot…", show_alert=True)
        DATA_DIR.mkdir(exist_ok=True)
        TELEGRAM_RESTART_COOLDOWN_FILE.write_text(str(now_ts), encoding="utf-8")

        async def _restart_telegram():
            await asyncio.sleep(1.5)
            # Bajo run_telegram_bot_loop: no spawn; solo salir y el loop relanza (evita 2 procesos y bucles)
            under_loop = os.getenv("TELEGRAM_BOT_UNDER_LOOP", "").strip().lower() in ("1", "true", "yes")
            under_run_all = os.getenv("TELEGRAM_BOT_UNDER_RUN_ALL", "").strip().lower() in ("1", "true", "yes")
            if under_loop:
                log.info("Restart under loop: stopping (loop will relaunch).")
                await context.application.stop()
                return
            if not under_run_all:
                try:
                    script_path = os.path.join(PROJECT_ROOT, "scripts", "bots", "telegram_bot.py")
                    env = os.environ.copy()
                    env.pop("TELEGRAM_BOT_UNDER_RUN_ALL", None)
                    env.pop("TELEGRAM_BOT_UNDER_LOOP", None)
                    # El proceso nuevo espera antes de getUpdates para que este proceso suelte la API (evita 409 Conflict)
                    env["TELEGRAM_BOT_START_DELAY"] = "8"
                    subprocess.Popen(
                        [sys.executable, script_path],
                        cwd=PROJECT_ROOT,
                        env=env,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
                    )
                except Exception as e:
                    log.warning("Could not spawn new Telegram bot: %s", e)
            await context.application.stop()
            # Salida forzada para liberar getUpdates de inmediato y que el proceso nuevo no reciba 409 Conflict
            if not under_run_all:
                os._exit(0)

        asyncio.create_task(_restart_telegram())
        return
    # ── Parámetros ──────────────────────────────────────────────────────────
    if data == "params_15m":
        await query.edit_message_text(text=get_place_45_params(), reply_markup=bot_15m_keyboard(), parse_mode=None)
        return
    if data == "params_5m":
        await query.edit_message_text(text=get_place_45_5m_params(), reply_markup=bot_5m_keyboard(), parse_mode=None)
        return

    # ── Presets 5m (Fill ≤40% / Fill normal) ───────────────────────────────────
    if data == "config_5m_fill_low":
        await query.answer()
        ok, msg = _update_env_5m_fill_preset("low")
        try:
            from dotenv import load_dotenv
            load_dotenv(ENV_FILE)
        except Exception:
            pass
        icon = E["check"] if ok else E["warn"]
        await query.edit_message_text(
            text=f"{icon} {msg}\n\n{get_place_45_5m_params()}",
            reply_markup=bot_5m_keyboard(),
            parse_mode=None,
        )
        return
    if data == "config_5m_fill_normal":
        await query.answer()
        ok, msg = _update_env_5m_fill_preset("normal")
        try:
            from dotenv import load_dotenv
            load_dotenv(ENV_FILE)
        except Exception:
            pass
        icon = E["check"] if ok else E["warn"]
        await query.edit_message_text(
            text=f"{icon} {msg}\n\n{get_place_45_5m_params()}",
            reply_markup=bot_5m_keyboard(),
            parse_mode=None,
        )
        return

    # ── Start ────────────────────────────────────────────────────────────────
    async def _do_start(script_name: str, pid_file: Path, script_rel: str, kb_func):
        await query.answer()
        try:
            if _is_bot_running(pid_file):
                alert = f"{E['warn']} **{script_name}** ya está en ejecución."
            else:
                script_path = os.path.join(PROJECT_ROOT, "scripts", "bots", script_rel)
                ok, msg = _restart_script_by_pid(script_name, pid_file, script_path)
                alert = f"{E['check']} **{script_name}** iniciado." if ok else f"{E['warn']} **{script_name}:** {_escape_md(msg)}"
        except Exception as exc:
            alert = f"{E['warn']} **{script_name}:** Error — {_escape_md(str(exc))}"
        await asyncio.sleep(1.5)  # dar tiempo al proceso para escribir PID
        await query.edit_message_text(
            text=f"{alert}\n\nEstado actualizado.", reply_markup=kb_func(), parse_mode="Markdown"
        )

    if data == "start_15m":
        await _do_start("place_45", PLACE_45_PID_FILE, "place_45.py", bot_15m_keyboard)
        return
    if data == "start_5m":
        await _do_start("place_45_5m", PLACE_45_5M_PID_FILE, "place_45_5m.py", bot_5m_keyboard)
        return

    # ── Restart ──────────────────────────────────────────────────────────────
    async def _do_restart(script_name: str, pid_file: Path, script_rel: str, kb_func):
        await query.answer()
        try:
            DATA_DIR.mkdir(exist_ok=True)
            script_path = os.path.join(PROJECT_ROOT, "scripts", "bots", script_rel)
            under_run_all = os.getenv("TELEGRAM_BOT_UNDER_RUN_ALL", "").strip().lower() in ("1", "true", "yes")
            if under_run_all:
                RESTART_REQUEST_FILE.write_text(script_name, encoding="utf-8")
                alert = f"{E['check']} **{script_name}:** reinicio solicitado (run\\_all lo relanzará en breve)."
            else:
                ok, msg = _restart_script_by_pid(script_name, pid_file, script_path)
                alert = f"{E['check']} **{script_name}** reiniciado." if ok else f"{E['warn']} **{script_name}:** {_escape_md(msg)}"
        except Exception as exc:
            alert = f"{E['warn']} **{script_name}:** Error — {_escape_md(str(exc))}"
        await asyncio.sleep(1.5)
        await query.edit_message_text(
            text=f"{alert}\n\nEstado actualizado.", reply_markup=kb_func(), parse_mode="Markdown"
        )

    if data == "restart_15m":
        await _do_restart("place_45", PLACE_45_PID_FILE, "place_45.py", bot_15m_keyboard)
        return
    if data == "restart_5m":
        await _do_restart("place_45_5m", PLACE_45_5M_PID_FILE, "place_45_5m.py", bot_5m_keyboard)
        return
    # compatibilidad con callback antiguo
    if data == "restart_place45":
        await _do_restart("place_45", PLACE_45_PID_FILE, "place_45.py", bot_15m_keyboard)
        return

    # ── Pause / Resume ───────────────────────────────────────────────────────
    async def _do_pause(script_name: str, pause_file: Path, kb_func):
        await query.answer()
        try:
            DATA_DIR.mkdir(exist_ok=True)
            pause_file.write_text("1", encoding="utf-8")
            alert = f"⏸ **{script_name}** pausado."
        except Exception as exc:
            alert = f"{E['warn']} **{script_name}** error al pausar: {_escape_md(str(exc))}"
        await query.edit_message_text(text=alert, reply_markup=kb_func(), parse_mode="Markdown")

    async def _do_resume(script_name: str, pause_file: Path, kb_func):
        await query.answer()
        try:
            if pause_file.exists():
                pause_file.unlink()
            alert = f"▶️ **{script_name}** reanudado."
        except Exception as exc:
            alert = f"{E['warn']} **{script_name}** error al reanudar: {_escape_md(str(exc))}"
        await query.edit_message_text(text=alert, reply_markup=kb_func(), parse_mode="Markdown")

    if data == "pause_15m":
        await _do_pause("place_45", PAUSE_PLACE_45_FILE, bot_15m_keyboard)
        return
    if data == "resume_15m":
        await _do_resume("place_45", PAUSE_PLACE_45_FILE, bot_15m_keyboard)
        return
    if data == "pause_5m":
        await _do_pause("place_45_5m", PAUSE_PLACE_45_5M_FILE, bot_5m_keyboard)
        return
    if data == "resume_5m":
        await _do_resume("place_45_5m", PAUSE_PLACE_45_5M_FILE, bot_5m_keyboard)
        return
    if data == "graceful_stop_5m":
        await query.answer()
        try:
            DATA_DIR.mkdir(exist_ok=True)
            GRACEFUL_STOP_5M_FILE.write_text("1", encoding="utf-8")
            alert = (
                f"🛑 **Parada segura (place\\_45\\_5m)** activada.\n\n"
                "El bot dejará de abrir nuevos mercados y solo hará redeems (y bails si toca) hasta quedar vacío. "
                "Cuando termine, recibirás una notificación por Telegram y el bot se detendrá."
            )
        except Exception as exc:
            alert = f"{E['warn']} Error al activar parada segura: {_escape_md(str(exc))}"
        await query.edit_message_text(text=alert, reply_markup=bot_5m_keyboard(), parse_mode="Markdown")
        return
    # compatibilidad con callbacks antiguos
    if data == "pause_place45":
        await _do_pause("place_45", PAUSE_PLACE_45_FILE, bot_15m_keyboard)
        return
    if data == "resume_place45":
        await _do_resume("place_45", PAUSE_PLACE_45_FILE, bot_15m_keyboard)
        return
    if data == "pause_copy":
        await query.answer()
        try:
            DATA_DIR.mkdir(exist_ok=True)
            PAUSE_COPY_TRADER_FILE.write_text("1", encoding="utf-8")
        except Exception:
            pass
        return
    if data == "resume_copy":
        await query.answer()
        try:
            if PAUSE_COPY_TRADER_FILE.exists():
                PAUSE_COPY_TRADER_FILE.unlink()
        except Exception:
            pass
        return

    if data == "redeem_menu":
        await query.answer()
        # Avoid underscore in "place 45" to prevent Markdown parse issues.
        await query.edit_message_text(
            text=f"{E['money']} **Redeem**\n\nChoose method:\n• **Relayer**: gasless (same as place 45).\n• **Onchain**: pays gas in POL.",
            reply_markup=redeem_submenu_keyboard(),
            parse_mode="Markdown",
        )
        return

    async def _run_backtest_and_respond(script_path: str, args: list, days: str, label: str):
        kelly = os.getenv("PLACE_45_KELLY_FRACTION", "0.15")
        bail  = os.getenv("PLACE_45_BAIL_PRICE",     "0.68")
        cmd_preview = f"`backtest_kelly.py --days {days} --sims 5000 --kelly {kelly} --bail-price {bail}`"
        await query.edit_message_text(
            text=(
                f"{E['settings']} **Backtest Kelly** ({label})\n\n"
                f"{E['refresh']} Ejecutando {cmd_preview}\n\n"
                "_Puede tardar hasta 60 segundos…_"
            ),
            reply_markup=calibration_keyboard(),
            parse_mode="Markdown",
        )
        try:
            proc = await asyncio.to_thread(
                lambda: subprocess.run(
                    [sys.executable, script_path] + args,
                    cwd=PROJECT_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=180,
                    encoding="utf-8",
                    errors="replace",
                )
            )
            out  = (proc.stdout or "").strip()
            err  = (proc.stderr or "").strip()
            if proc.returncode == 0:
                # Extraer las líneas más relevantes del output (recomendaciones + P95 DD + kelly safe)
                important = []
                for line in out.splitlines():
                    low = line.lower()
                    if any(kw in low for kw in (
                        "kelly", "recomend", "p95", "drawdown", "fill", "bail",
                        "roi", "both", "maker", "taker", "safe", "fraction",
                    )):
                        important.append(line.strip())
                snippet = "\n".join(important[-20:]) if important else out[-600:]
                alert = (
                    f"{E['check']} **Backtest {label} completado.**\n\n"
                    f"```\n{snippet[:900]}\n```\n\n"
                    f"_Kelly actual: {kelly} | Bail: {bail}_"
                )
            else:
                short = (err or out).strip()[:300]
                alert = (
                    f"{E['warn']} **Backtest {label} falló** (code {proc.returncode}).\n\n"
                    f"```\n{short}\n```"
                )
        except subprocess.TimeoutExpired:
            alert = f"{E['warn']} **Backtest timeout** (3 min). Prueba con menos --sims o ejecuta desde terminal."
        except Exception as e:
            log.exception("calib_backtest_%s", label)
            alert = f"{E['warn']} **Error backtest:** {_escape_md(str(e)[:200])}"
        await query.edit_message_text(
            text=alert,
            reply_markup=calibration_keyboard(),
            parse_mode="Markdown",
        )

    async def _run_redeem_and_respond(script_path: str, args: list, label: str):
        await query.edit_message_text(
            text=f"{E['money']} **Redeem {label}**\n\n{E['refresh']} In progress… This may take up to 2 minutes.",
            reply_markup=redeem_submenu_keyboard(),
            parse_mode="Markdown",
        )
        try:
            proc = await asyncio.to_thread(
                lambda: subprocess.run(
                    [sys.executable, script_path] + args,
                    cwd=PROJECT_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
            )
            out = (proc.stdout or "").strip() or ""
            err = (proc.stderr or "").strip()
            try:
                summary = await build_dashboard_text_async()
            except Exception as e:
                summary = f"{E['chart']} **Dashboard**\n\n{E['warn']} Could not refresh: {_escape_md(str(e))}"
            if proc.returncode == 0:
                alert = f"{E['check']} **Redeem {label} finished successfully.**"
                if out:
                    alert += f"\n_{_escape_md(out[:200])}_" if len(out) <= 200 else f"\n_{_escape_md(out[:197])}…_"
            else:
                alert = f"{E['warn']} **Redeem {label} failed** (code {proc.returncode})."
                short = (err or out).strip()[:150]
                if short:
                    alert += f"\n_{_escape_md(short)}_"
            await query.edit_message_text(text=f"{alert}\n\n{summary}", reply_markup=bots_keyboard(), parse_mode="Markdown")
        except subprocess.TimeoutExpired:
            try:
                summary = await build_dashboard_text_async()
            except Exception:
                summary = f"{E['chart']} **Dashboard**"
            await query.edit_message_text(
                text=f"{E['warn']} **Redeem timeout** (2 min). Check logs.\n\n{summary}",
                reply_markup=bots_keyboard(),
                parse_mode="Markdown",
            )
        except Exception as e:
            log.exception("redeem_%s", label.lower())
            try:
                summary = await build_dashboard_text_async()
            except Exception:
                summary = f"{E['chart']} **Dashboard**"
            await query.edit_message_text(
                text=f"{E['warn']} **Redeem error:** {_escape_md(str(e))}\n\n{summary}",
                reply_markup=bots_keyboard(),
                parse_mode="Markdown",
            )

    if data == "redeem_relayer":
        await query.answer()
        # Aviso si el bot 5m está activo: comparten API/wallet → posible 429 si ambos redeems a la vez
        _pid_5m = _current_bot_pid()
        if _pid_5m is not None:
            log.info("[REDEEM] Bot 5m activo (PID %s) — usuario lanzó Redeem desde Telegram; posible límite de tasa compartido", _pid_5m)
        redeem_script = os.path.join(PROJECT_ROOT, "scripts", "redeem", "redeem_manual.py")
        await _run_redeem_and_respond(redeem_script, [], "Relayer")
        return

    if data == "redeem_onchain":
        await query.answer()
        _pid_5m = _current_bot_pid()
        if _pid_5m is not None:
            log.info("[REDEEM] Bot 5m activo (PID %s) — usuario lanzó Redeem Onchain desde Telegram", _pid_5m)
        onchain_script = os.path.join(PROJECT_ROOT, "scripts", "redeem", "redeem_manual_onchain.py")
        await _run_redeem_and_respond(onchain_script, ["--all"], "Onchain")
        return

    # ── Calibration ────────────────────────────────────────────────────────────
    if data == "calibration":
        await query.answer()
        await query.edit_message_text(
            text=build_calibration_text(),
            reply_markup=calibration_keyboard(),
            parse_mode="Markdown",
        )
        return

    if data == "calib_fill_stats":
        await query.answer()
        text = _read_fill_stats_from_log()
        await query.edit_message_text(
            text=text,
            reply_markup=calibration_keyboard(),
            parse_mode="Markdown",
        )
        return

    if data in ("calib_bt_30d", "calib_bt_14d", "calib_bt_7d"):
        await query.answer()
        days_map = {"calib_bt_30d": ("30", "mensual"), "calib_bt_14d": ("14", "post-cambio"), "calib_bt_7d": ("7", "post-bail")}
        days, label = days_map[data]
        kelly = os.getenv("PLACE_45_KELLY_FRACTION", "0.15")
        bail  = os.getenv("PLACE_45_BAIL_PRICE",     "0.68")
        backtest_script = os.path.join(PROJECT_ROOT, "scripts", "tools", "backtest_kelly.py")
        if not os.path.isfile(backtest_script):
            await query.edit_message_text(
                text=f"{E['warn']} **Calibración**\n\nEl script `backtest_kelly.py` no está en esta instalación.\nAñádelo en `scripts/` o `scripts/tools/` para usar esta función.",
                reply_markup=calibration_keyboard(),
                parse_mode="Markdown",
            )
            return
        args  = ["--days", days, "--sims", "5000", "--kelly", kelly, "--bail-price", bail]
        await _run_backtest_and_respond(backtest_script, args, days, label)
        return


def main():
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        log.error("Missing TELEGRAM_BOT_TOKEN in .env (create a bot with @BotFather)")
        sys.exit(1)

    # Tras "Restart Telegram bot" el proceso anterior spawnea este y se apaga; esperar evita 409 Conflict (dos getUpdates)
    start_delay = os.getenv("TELEGRAM_BOT_START_DELAY", "").strip()
    if start_delay:
        try:
            secs = int(start_delay)
            if secs > 0:
                log.info("Waiting %s s for previous instance to release Telegram API…", secs)
                time.sleep(secs)
        except ValueError:
            pass

    from telegram import Update
    from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes
    async def error_handler(update, context):
        if context.error:
            err_str = str(context.error)
            if "not modified" in err_str.lower():
                return
            log.warning("Telegram: %s", context.error)

    try:
        app = Application.builder().token(token).build()
        app.add_handler(CommandHandler("start", start))
        app.add_handler(CommandHandler("summary", cmd_summary))
        app.add_handler(CommandHandler("pos", cmd_pos))
        app.add_handler(CommandHandler("bots", cmd_bots))
        app.add_handler(CommandHandler("redeem", cmd_redeem))
        app.add_handler(CommandHandler("calibration", cmd_calibration))
        app.add_handler(CommandHandler("help", cmd_help))
        app.add_handler(CallbackQueryHandler(button))
        app.add_error_handler(error_handler)

        # --- Job periódico: enviar alertas pendientes de los bots ---
        _alert_chat_ids: list[int] = []
        _raw_ids = os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "").strip()
        if _raw_ids:
            for _cid in _raw_ids.split(","):
                try:
                    _alert_chat_ids.append(int(_cid.strip()))
                except ValueError:
                    pass

        if _alert_chat_ids:
            _LEVEL_EMOJI = {"info": "ℹ️", "warn": "⚠️", "error": "🔴", "critical": "🚨", "gain": "💰"}
            _summary_after_alert_sec = max(60, int(os.getenv("TELEGRAM_SUMMARY_AFTER_ALERT_SECONDS", "120")))
            _summary_follow_up_job: list = [None]  # job programado para reenviar dashboard; se cancela si llega otra alerta

            def _format_alert(entry: dict) -> str:
                level = entry.get("level", "info")
                source = entry.get("source", "bot")
                msg = entry.get("msg", "")
                tag = "[5m]" if source == "place_45_5m" else ("[15m]" if source == "place_45" else "")
                if level == "error":
                    return _tg_safe(f"🚨 ERROR {tag}\n\n{msg}".strip())
                if level == "critical":
                    return _tg_safe(f"🚨🚨 CRÍTICO {tag}\n\n{msg}".strip())
                if level == "gain":
                    return _tg_safe(f"💰 {msg}")
                emoji = _LEVEL_EMOJI.get(level, "ℹ️")
                return _tg_safe(f"{emoji} {msg}")

            async def _send_summary_follow_up(context: ContextTypes.DEFAULT_TYPE) -> None:
                """Actualiza o envía el dashboard en los chats de alertas (un solo mensaje por chat)."""
                _summary_follow_up_job[0] = None
                try:
                    text = await build_dashboard_text_async()
                except Exception as e:
                    log.exception("summary follow-up después de alerta")
                    text = f"{E['chart']} **Dashboard**\n\n{E['warn']} Error: {_escape_md(str(e))}"
                for cid in _alert_chat_ids:
                    try:
                        await _send_or_update_dashboard(
                            context.bot, cid, text, main_keyboard(),
                        )
                    except Exception:
                        pass

            async def _send_pending_alerts(context: ContextTypes.DEFAULT_TYPE) -> None:
                from src.utils.alerts import read_pending_alerts
                pending = read_pending_alerts(mark_sent=True)
                if not pending:
                    return
                # Agrupar por texto formateado: enviar una sola vez por mensaje único, con "(x N)" si hay repeticiones
                grouped: dict[str, list[dict]] = {}
                for entry in pending:
                    text = _format_alert(entry)
                    if text not in grouped:
                        grouped[text] = []
                    grouped[text].append(entry)
                # Limitar a 15 mensajes únicos por ciclo (rate-limit Telegram)
                items = list(grouped.items())[:15]
                for text, entries in items:
                    if len(entries) > 1:
                        text = f"{text}\n\n_(mismo mensaje × %d)_" % len(entries)
                    for cid in _alert_chat_ids:
                        try:
                            await context.bot.send_message(chat_id=cid, text=text)
                        except Exception:
                            pass
                    await asyncio.sleep(0.35)
                # Reenviar el dashboard como último mensaje para que las alertas queden detrás (menú principal siempre al final)
                for cid in _alert_chat_ids:
                    try:
                        await _resend_dashboard_as_last_message(context.bot, cid)
                    except Exception as e:
                        log.debug("Resend dashboard tras alerta: %s", str(e)[:80])
                    await asyncio.sleep(0.2)
                # Opcional: refrescar de nuevo el dashboard en N segundos (actualiza datos)
                if getattr(context.application, "job_queue", None) is not None and _summary_follow_up_job[0] is None:
                    _summary_follow_up_job[0] = context.application.job_queue.run_once(
                        _send_summary_follow_up, _summary_after_alert_sec, name="summary_after_alert"
                    )

            if getattr(app, "job_queue", None) is not None:
                app.job_queue.run_repeating(_send_pending_alerts, interval=15, first=10,
                                            name="alert_poller")
                log.info("Alert poller activo — revisando alertas cada 15s para %d chat(s)", len(_alert_chat_ids))
            else:
                log.warning(
                    "Alertas push no disponibles: instala el extra job-queue: pip install \"python-telegram-bot[job-queue]\""
                )
        else:
            log.info("TELEGRAM_ALLOWED_CHAT_IDS no configurado — alertas push desactivadas")

        log.info("Telegram bot active. Send /start in Telegram.")
        app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)
    except KeyboardInterrupt:
        log.info("Telegram bot stopped (Ctrl+C).")
    except Exception as e:
        log.exception("Telegram bot failed: %s", e)
        sys.exit(1)
    finally:
        log.info("Telegram bot exited.")


if __name__ == "__main__":
    main()
