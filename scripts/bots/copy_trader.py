"""
Bot copy-trading: captar BUY y SELL del trader lo mas rapido posible.
- BUY/SELL: poll Data API cada FETCH_INTERVAL (default 0.5s; si el trader vende poco, no hace falta mas rapido y se reduce carga API).
- Cierre/redeem: cuando el trader espera al cierre (~0.99), nosotros redimimos con relayer
  gasless (misma logica que place_45). place_45 solo redime BTC 15m/5m; copy_trader redime
  nuestras posiciones copiadas; no se obstruyen.
- Latencia: dependemos de cuando la API indexa el trade; luego 1 ciclo de poll + nuestra orden.
  Para predicciones no HFT suele ser suficiente.

Uso: python scripts/copy_trader.py

Requisitos .env:
  POLYMARKET_PRIVATE_KEY   — Clave de la wallet que opera
  COPY_TRADER_USER_ADDRESSES — Direcciones a copiar (coma); 1 trader = mas rapido)
  COPY_TRADER_PROXY_WALLET  — Nuestra wallet (posiciones/balance)
  POLYMARKET_BUILDER_*      — Opcional, para redeem gasless
  COPY_TRADER_FETCH_INTERVAL — Segundos entre polls (default 0.5; subir a 1.0 si quieres menos carga API)
"""
import asyncio
import atexit
import logging
import os
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import httpx

# Raíz del repo (script en scripts/bots/)
_PROJECT_ROOT = Path(__file__).resolve().parent
while _PROJECT_ROOT.name != "scripts":
    _PROJECT_ROOT = _PROJECT_ROOT.parent
PROJECT_ROOT = str(_PROJECT_ROOT.parent)
sys.path.insert(0, PROJECT_ROOT)

from src.bot.colores import C
from src.bot.fee_rate import get_fee_rate_bps, get_fee_rejection_hint
from src.polygon_rpc import get_polygon_w3
from dotenv import load_dotenv
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

# --- Logging ---
LOG_DIR = Path(PROJECT_ROOT) / "logs"
LOG_DIR.mkdir(exist_ok=True)
LOG_FILE = LOG_DIR / f"copy_trader_{datetime.now().strftime('%Y%m%d')}.log"
log = logging.getLogger("copy_trader")
log.setLevel(logging.DEBUG)
log.handlers.clear()
ch = logging.StreamHandler()
ch.setLevel(logging.INFO)
ch.setFormatter(logging.Formatter(f"{C.B}%(asctime)s{C.X} %(message)s", datefmt="%H:%M:%S"))
log.addHandler(ch)
fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
fh.setLevel(logging.DEBUG)
fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
log.addHandler(fh)

# Constantes redeem (igual que place_45)
CTF_ADDRESS = "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045"
USDC_ADDRESS = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
DATA_API = "https://data-api.polymarket.com"
ACTIVITY_URL = f"{DATA_API}/activity"
POSITIONS_URL = f"{DATA_API}/positions"
PAUSE_FILE = os.path.join(PROJECT_ROOT, "data", "pause_copy_trader.txt")
PID_FILE = os.path.join(PROJECT_ROOT, "data", "copy_trader.pid")


def _write_pid_file():
    os.makedirs(os.path.dirname(PID_FILE), exist_ok=True)
    with open(PID_FILE, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))


def _remove_pid_file():
    try:
        if os.path.exists(PID_FILE):
            os.remove(PID_FILE)
    except Exception:
        pass


SESSION_STATS = {
    "orders_placed": 0,
    "orders_failed": 0,
    "sells": 0,
    "redemptions": 0,
    "redeem_failed": 0,
    "errors": [],
}

redeem_r_requested = False
SESSION_START_TOTAL: float | None = None


def _start_redeem_r_listener():
    global redeem_r_requested
    if not sys.stdin.isatty():
        return
    def _thread():
        global redeem_r_requested
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    time.sleep(0.25)
                    if msvcrt.kbhit() and msvcrt.getch() in (b"r", b"R"):
                        redeem_r_requested = True
                else:
                    try:
                        line = input()
                        if line.strip().lower() == "r":
                            redeem_r_requested = True
                    except (EOFError, KeyboardInterrupt):
                        break
            except Exception:
                break
    t = threading.Thread(target=_thread, daemon=True)
    t.start()

# Config desde .env
def _user_addresses() -> list[str]:
    raw = os.getenv("COPY_TRADER_USER_ADDRESSES", "").strip()
    if not raw:
        return []
    return [a.strip() for a in raw.split(",") if a.strip()]

def _is_valid_evm_address(value: str) -> bool:
    """Validación básica de dirección EVM (0x + 40 hex)."""
    if not value:
        return False
    value = value.strip()
    if len(value) != 42 or not value.startswith("0x"):
        return False
    hex_part = value[2:]
    return all(c in "0123456789abcdefABCDEF" for c in hex_part)


def _eoa_from_private_key() -> str:
    """EOA derivada de POLYMARKET_PRIVATE_KEY (MetaMask)."""
    pk = os.getenv("POLYMARKET_PRIVATE_KEY", "").strip()
    if not pk or pk == "0xYOUR_PRIVATE_KEY_HERE":
        return ""
    try:
        from eth_account import Account
        return Account.from_key(pk).address
    except Exception:
        return ""


def _proxy_wallet() -> str:
    proxy = os.getenv("COPY_TRADER_PROXY_WALLET", "").strip() or os.getenv("POLYMARKET_PROXY_WALLET", "").strip()
    if proxy:
        if proxy in ("0xYOUR_PROXY_OR_EOA", "YOUR_PROXY_OR_EOA"):
            log.warning("COPY_TRADER_PROXY_WALLET is placeholder; falling back to EOA.")
        elif _is_valid_evm_address(proxy):
            return proxy
        else:
            log.warning("COPY_TRADER_PROXY_WALLET invalid (%s); falling back to EOA.", proxy[:18])
    return _eoa_from_private_key()

# Límite total $ para copiar (no superar este uso aunque haya más balance)
COPY_TOTAL_BUDGET = max(1.0, min(500.0, float(os.getenv("COPY_TRADER_TOTAL_BUDGET", "50") or 50)))
# Estrategia: 'PERCENTAGE' = COPY_SIZE % de COPY_TOTAL_BUDGET con caps; 'FIXED' = legacy (COPY_SIZE_USD * PCT/100)
COPY_STRATEGY = (os.getenv("COPY_TRADER_STRATEGY", "PERCENTAGE") or "PERCENTAGE").strip().upper()
COPY_SIZE = max(1, min(100, int(os.getenv("COPY_TRADER_COPY_SIZE", "6"))))  # % cuando COPY_STRATEGY == 'PERCENTAGE'
# Tamaño por operación (legacy cuando COPY_STRATEGY == 'FIXED'): (COPY_SIZE_USD * PCT/100) con max COPY_MAX_USD_PER_MARKET
COPY_SIZE_USD = max(0.5, min(50.0, float(os.getenv("COPY_TRADER_COPY_SIZE_USD", "15.0"))))
COPY_PCT = max(1, min(100, int(os.getenv("COPY_TRADER_PCT", "65"))))
COPY_MAX_USD_PER_MARKET = max(1.0, min(100.0, float(os.getenv("COPY_TRADER_MAX_USD_PER_MARKET", "10"))))
# Límites por orden y por mercado (estrategia PERCENTAGE)
MAX_ORDER_SIZE_USD = max(0.5, min(100.0, float(os.getenv("COPY_TRADER_MAX_ORDER_SIZE_USD", "5"))))
MIN_ORDER_SIZE_USD = max(1.0, min(10.0, float(os.getenv("COPY_TRADER_MIN_ORDER_SIZE_USD", "1.0"))))  # Polymarket ~1$ mínimo
MAX_POSITION_SIZE_USD = max(1.0, min(500.0, float(os.getenv("COPY_TRADER_MAX_POSITION_SIZE_USD", "10"))))
FETCH_INTERVAL = max(0.3, min(2.0, float(os.getenv("COPY_TRADER_FETCH_INTERVAL", "0.5"))))
REDEEM_INTERVAL = max(30, int(float(os.getenv("COPY_TRADER_REDEEM_INTERVAL_SECONDS", "900") or 900)))
# Máx. redeems por pasada (1 redeem = 1 tx). Con 100 tx/día: usar 5 y REDEEM_INTERVAL 600–900 s
MAX_REDEEMS_PER_RUN = max(0, int(os.getenv("COPY_TRADER_MAX_REDEEMS_PER_RUN", "5") or 0))  # 0 = sin límite
# Delay entre cada redeem en la misma pasada (evitar 429: relayer 25/min). 0 = desactivado. Recomendado 3.
RELAYER_DELAY_BETWEEN_REDEEMS = max(0.0, float(os.getenv("RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS", "0") or 0))
ACTIVITY_LIMIT = max(50, min(500, int(os.getenv("COPY_TRADER_ACTIVITY_LIMIT", "200"))))
PREVIEW_MODE = os.getenv("COPY_TRADER_PREVIEW_MODE", "false").strip().lower() in ("true", "1", "yes")
# Maximo de compras por mercado (asset); 0 = sin limite
MAX_BUYS_PER_MARKET = max(0, int(os.getenv("COPY_TRADER_MAX_BUYS_PER_MARKET", "2")))
# Skip BTC 15m markets (place_45 handles those)
SKIP_BTC_15M = os.getenv("COPY_TRADER_SKIP_BTC_15M", "true").strip().lower() in ("true", "1", "yes")
# Segundos entre cada consulta al relayer por estado del redeem (más bajo = confirmación más rápida).
REDEEM_STATUS_POLL_INTERVAL = max(1.0, min(10.0, float(os.getenv("COPY_TRADER_REDEEM_STATUS_POLL_INTERVAL", "2") or 2)))
# Timeout HTTP para Data API (positions, activity). Más bajo = fallo más rápido.
DATA_API_HTTP_TIMEOUT = max(5, min(30, int(os.getenv("COPY_TRADER_DATA_API_HTTP_TIMEOUT", "10") or 10)))
# Si el relayer devuelve 429, on-chain y no relayer hasta pasado este cooldown (1 h por defecto).
AUTO_ONCHAIN_ON_429 = os.getenv("COPY_TRADER_AUTO_ONCHAIN_ON_429", "true").strip().lower() in ("true", "1", "yes")
REDEEM_ONCHAIN_COOLDOWN_SECONDS = max(0, int(os.getenv("COPY_TRADER_REDEEM_ONCHAIN_COOLDOWN_SECONDS", "3600") or 3600))
_use_onchain_next_redeem_pass = False
_onchain_until_ts = 0.0
# Reserva en wallet: no operar si el balance quedaría por debajo (CLOB)
_MIN_RESERVE = float(os.getenv("COPY_TRADER_MIN_WALLET_RESERVE", "50") or "50")
MIN_WALLET_RESERVE = max(1.0, min(1000.0, _MIN_RESERVE))

# --- Filtros "Informed Trader" (Opción C) ---
# Sólo copiar si el trade original era de al menos este tamaño (USD).
# Traders informados apuestan cantidades significativas; bots arb suelen hacer trades pequeños.
COPY_MIN_TRADE_USD = max(0.0, float(os.getenv("COPY_TRADER_MIN_TRADE_USD", "5.0") or "5.0"))
# Sólo copiar si el trade tiene menos de estos segundos de antigüedad.
# Si el trade es viejo, el precio ya se movió y el edge se fue.
COPY_MAX_AGE_SECONDS = max(0, int(float(os.getenv("COPY_TRADER_MAX_AGE_SECONDS", "300") or "300")))
# Máximo deslizamiento permitido respecto al precio original del trader.
# Si best_ask > trader_price * (1 + COPY_MAX_SLIPPAGE), el mercado ya se corrigió → skip.
# 0.05 = 5%. Ejemplo: trader compró a 0.40, ahora el ask está en 0.43 (7.5%) → skip.
COPY_MAX_SLIPPAGE = max(0.0, float(os.getenv("COPY_TRADER_MAX_SLIPPAGE", "0.05") or "0.05"))
# Rango de precios válidos para copiar. Evita mercados casi-seguros (>90¢) o testimoniales (<5¢).
COPY_PRICE_MIN = max(0.0, float(os.getenv("COPY_TRADER_PRICE_MIN", "0.05") or "0.05"))
COPY_PRICE_MAX = min(1.0, float(os.getenv("COPY_TRADER_PRICE_MAX", "0.90") or "0.90"))
# Si True, detecta y descarta trades de ambos lados del mismo mercado (patrón arbitrajista).
COPY_SKIP_ARB_PATTERN = os.getenv("COPY_TRADER_SKIP_ARB_PATTERN", "true").strip().lower() in ("true", "1", "yes")


def _is_arb_pattern(trades: list) -> set[str]:
    """Devuelve el conjunto de asset_ids que forman patrón arbitrajista.

    Un trader que compra ambos lados (YES y NO) del mismo mercado en la
    misma tanda de trades es un arbitrajista, no un trader informado.
    Descartamos todos los assets de ese condition_id.
    """
    buys_by_cid: dict[str, set[str]] = {}
    for t in trades:
        if (t.get("side") or "BUY").upper() != "BUY":
            continue
        cid = t.get("conditionId") or t.get("condition_id") or ""
        asset = str(t.get("asset") or t.get("assetId") or "")
        if cid and asset:
            buys_by_cid.setdefault(cid, set()).add(asset)

    arb_assets: set[str] = set()
    for cid, assets in buys_by_cid.items():
        if len(assets) >= 2:  # Compró ambos lados del mismo mercado → arb
            arb_assets.update(assets)
    return arb_assets


def _copy_usd_amount() -> float:
    """USD por operación. PERCENTAGE: COPY_SIZE % de COPY_TOTAL_BUDGET entre MIN y MAX_ORDER_SIZE_USD. FIXED: legacy."""
    if COPY_STRATEGY == "PERCENTAGE":
        raw = COPY_TOTAL_BUDGET * (COPY_SIZE / 100.0)
        return max(MIN_ORDER_SIZE_USD, min(MAX_ORDER_SIZE_USD, raw))
    return min(COPY_SIZE_USD * (COPY_PCT / 100.0), COPY_MAX_USD_PER_MARKET)


def _position_maps(positions: list) -> tuple[dict[str, float], dict[str, str], dict[str, float]]:
    """(position_value_by_cid, asset_to_cid, position_value_by_asset) para cap por mercado/asset."""
    position_value_by_cid: dict[str, float] = {}
    asset_to_cid: dict[str, str] = {}
    position_value_by_asset: dict[str, float] = {}
    for p in positions:
        cid = p.get("conditionId") or p.get("condition_id") or ""
        aid = str(p.get("asset") or p.get("assetId") or "")
        if not aid:
            continue
        val = _position_value_usd(p)
        position_value_by_asset[aid] = position_value_by_asset.get(aid, 0) + val
        if cid:
            asset_to_cid[aid] = cid
            position_value_by_cid[cid] = position_value_by_cid.get(cid, 0) + val
    return position_value_by_cid, asset_to_cid, position_value_by_asset


def get_usdc_balance(wallet_address: str) -> float:
    """Saldo USDC.e en Polygon (MetaMask EOA)."""
    if not wallet_address:
        return -1.0
    try:
        from web3 import Web3
        w3 = get_polygon_w3()
        data = "0x70a08231" + wallet_address[2:].zfill(64)
        result = w3.eth.call({"to": Web3.to_checksum_address(USDC_ADDRESS), "data": data})
        return int(result.hex(), 16) / 1e6
    except Exception:
        return -1.0


def _position_value_usd(p: dict) -> float:
    """Valor en USD de una posición: currentValue o size * avgPrice."""
    try:
        v = p.get("currentValue")
        if v is not None and v != "":
            return float(v)
    except (TypeError, ValueError):
        pass
    size = float(p.get("size") or 0)
    avg = float(p.get("avgPrice") or p.get("avg_price") or 0.5)
    return size * avg


_last_summary_error_count = 0  # para no repetir errores ya mostrados

import re as _re_mod
_ANSI_RE = _re_mod.compile(r'\x1b\[[0-9;]*m')
_BOX_W = 55  # visible chars between │ and │


def _box_line(text: str) -> str:
    """Pad text (may contain ANSI codes) to _BOX_W visible chars, then reset."""
    vis = len(_ANSI_RE.sub('', text))
    return text + C.X + ' ' * max(0, _BOX_W - vis)


def _bl(text: str) -> None:
    """Log one content line inside the summary box."""
    log.info("%s│%s│%s", C.B, _box_line(text), C.B + C.X)


def _short_market_title(title: str) -> str:
    """Extract market time slot if present; fallback to trimmed title."""
    m = _re_mod.search(r"\d{1,2}:\d{2}[AP]M[-–]\d{1,2}:\d{2}[AP]M", title)
    return m.group(0) if m else title[:30]


def _merge_positions(positions: list) -> list[dict]:
    """Group UP+DN positions per market into one row."""
    by_cid: dict[str, dict] = {}
    for p in positions:
        cid = p.get("conditionId") or p.get("condition_id") or p.get("asset", "")
        if cid not in by_cid:
            by_cid[cid] = {
                "title": p.get("title") or p.get("slug") or "?",
                "shares": 0.0,
                "value": 0.0,
            }
        by_cid[cid]["shares"] += float(p.get("size") or 0)
        by_cid[cid]["value"] += _position_value_usd(p)
    return list(by_cid.values())


def _log_session_summary(proxy: str = "", positions: list | None = None, loop_count: int = 0, next_redeem_s: float = 0):
    """Summary visual style igual que place_45 (box + tabla + ROI)."""
    global _last_summary_error_count, SESSION_START_TOTAL
    positions = positions or []
    merged = _merge_positions(positions)
    n_mkts = len(merged)
    usdc = get_usdc_balance(proxy) if proxy else -1
    pos_val = sum(m["value"] for m in merged)
    total = (usdc + pos_val) if usdc >= 0 else pos_val
    _session_roi = None
    if total >= 0:
        if SESSION_START_TOTAL is None:
            SESSION_START_TOTAL = total
        if SESSION_START_TOTAL and SESSION_START_TOTAL > 0:
            pnl = total - SESSION_START_TOTAL
            roi_pct = (pnl / SESSION_START_TOTAL) * 100.0
            _session_roi = {
                "start_balance": SESSION_START_TOTAL,
                "pnl": round(pnl, 2),
                "roi_pct": round(roi_pct, 2),
            }
    try:
        from src.bot.balance_log import update_bot_balance
        update_bot_balance("copy_trader", usdc if usdc >= 0 else None, total, len(positions))
    except Exception:
        pass

    top_fill = "─── SESSION SUMMARY " + "─" * (_BOX_W - 20)
    log.info("")
    log.info("%s┌%s┐%s", C.B, top_fill, C.X)

    # Linea 1: balances
    usdc_str = f"${usdc:.2f}" if usdc >= 0 else "—"
    pos_str = f"${pos_val:.2f}"
    _bl(f" {C.Y}USDC.e {usdc_str:<9}{C.X}Pos: {n_mkts} ({C.Y}{pos_str}{C.X})  Total: {C.Y}${total:.2f}{C.X}")

    # Linea 2: stats de copy_trader
    o_ok = SESSION_STATS["orders_placed"]
    o_err = SESSION_STATS["orders_failed"]
    sells = SESSION_STATS["sells"]
    r_ok = SESSION_STATS["redemptions"]
    r_err = SESSION_STATS["redeem_failed"]
    o_col = C.G if o_err == 0 else C.Y
    r_col = C.C if r_err == 0 else C.Y
    _bl(f" Buy: {o_col}{o_ok} ok {o_err} err{C.X}  Sell: {sells}  Redeem: {r_col}{r_ok} ok {r_err} err{C.X}")

    # Linea 3: ciclo + redeem
    _bl(f" Ciclo #{loop_count}  |  Next redeem: {next_redeem_s:.0f}s")

    # Errores nuevos desde ultimo summary
    all_errors = SESSION_STATS.get("errors", [])
    new_errors = all_errors[_last_summary_error_count:]
    _last_summary_error_count = len(all_errors)
    if new_errors:
        for err in new_errors[-3:]:
            msg = (err.get("error") or err.get("hint") or err.get("side") or "?")[:60]
            _bl(f"  {C.Y}! {msg}{C.X}")

    # Posiciones agrupadas por mercado
    if merged:
        _bl(f" {C.B}{'Mercado':<22}  {'Shares':>6}  {'Valor':>8}{C.X}")
        log.info("%s│%s│%s", C.B, _box_line(f" {'─'*22}  {'─'*6}  {'─'*8}"), C.B + C.X)
        for m in merged[:6]:
            slot = _short_market_title(m["title"])
            _bl(f"   {C.Y}{slot:<22}{C.X}  {m['shares']:>6.0f}  ${m['value']:>7.2f}")

    # ROI de sesion (desde el arranque actual del bot)
    if _session_roi:
        pnl_col = C.G if _session_roi["pnl"] >= 0 else C.R
        sign = "+" if _session_roi["pnl"] >= 0 else ""
        _bl(
            f" Session ROI  base ${_session_roi['start_balance']:.2f}"
            f"  PnL {pnl_col}{sign}${_session_roi['pnl']:.2f}{C.X}"
            f"  ({pnl_col}{sign}{_session_roi['roi_pct']:.2f}%{C.X})"
        )

    log.info("%s└%s┘%s", C.B, "─" * _BOX_W, C.X)


def _simple_error(e: Exception, max_len: int = 60) -> str:
    """Short user-facing error message from API/relayer exceptions. Identifies 429, 400 (allowance vs balance), etc."""
    code = getattr(e, "status_code", None)
    raw = getattr(e, "error_message", None)
    if raw is not None and isinstance(raw, dict):
        msg = raw.get("error") or raw.get("message") or raw.get("msg")
        if msg is None and raw:
            msg = next((v for v in raw.values() if isinstance(v, str)), None)
        msg = (msg or "").strip()
    else:
        msg = (raw if isinstance(raw, str) else None) or getattr(e, "message", None) or ""
    if msg:
        msg = msg.split("\n")[0].strip().replace("\r", "")[:80]
    if msg and ("status_code" in msg or "error_message" in msg or "Exception[" in msg):
        msg = ""
    full_text = (msg + " " + str(e)).lower()
    if code is not None:
        if code == 400:
            if "allowance" in full_text:
                hint = "insufficient allowance — approve USDC.e on Polymarket (Settings → Approve)"
            elif "balance" in full_text or "insufficient" in full_text:
                hint = "insufficient balance — deposit USDC.e on Polymarket (must be USDC.e, not native USDC)"
            elif "size" in full_text or "minimum" in full_text or "invalid" in full_text:
                hint = (msg or "order size invalid") + " — Polymarket puede exigir mínimo ~$5; sube COPY_TRADER_COPY_SIZE_USD"
            else:
                hint = msg or "bad request — check allowance/balance (use USDC.e)"
        elif code == 429:
            hint = "rate limit — too many requests per day (~100 tx); will retry later"
        elif code == 401:
            hint = msg or "unauthorized — check API keys / relayer"
        elif code == 500 or code >= 502:
            hint = msg or "server error — try again later"
        else:
            hint = msg or f"HTTP {code}"
        return f"{code}: {hint}"
    s = str(e).lower()
    if "429" in str(e):
        return "429: rate limit — too many requests per day (~100 tx); will retry later"
    if "rate limit" in s:
        return "rate limit — too many requests; will retry later"
    if "400" in str(e) or "allowance" in s or "balance" in s:
        if "allowance" in s:
            return "400: insufficient allowance — approve USDC.e on Polymarket (Settings → Approve)"
        if "balance" in s or "insufficient" in s:
            return "400: insufficient balance — deposit USDC.e on Polymarket (must be USDC.e, not native USDC)"
    return msg or type(e).__name__


def init_clob_client():
    """CLOB client igual que place_45."""
    from py_clob_client.client import ClobClient
    from py_clob_client.clob_types import ApiCreds
    pk = os.environ.get("POLYMARKET_PRIVATE_KEY", "")
    if not pk:
        raise ValueError("POLYMARKET_PRIVATE_KEY no esta en .env")
    client = ClobClient("https://clob.polymarket.com", chain_id=137, key=pk, signature_type=0)
    api_key = os.getenv("POLYMARKET_API_KEY", "")
    api_secret = os.getenv("POLYMARKET_API_SECRET", "")
    passphrase = os.getenv("POLYMARKET_PASSPHRASE", "")
    if api_key and api_secret and passphrase:
        creds = ApiCreds(api_key=api_key, api_secret=api_secret, api_passphrase=passphrase)
    else:
        creds = client.derive_api_key()
        log.info("%sAPI credentials derived%s", C.B, C.X)
    client.set_api_creds(creds)
    return client


def init_relayer():
    """Relayer gasless igual que place_45."""
    from py_builder_relayer_client.client import RelayClient
    from py_builder_signing_sdk.config import BuilderConfig, BuilderApiKeyCreds
    bk = os.getenv("POLYMARKET_BUILDER_API_KEY", "")
    bs = os.getenv("POLYMARKET_BUILDER_SECRET", "")
    bp = os.getenv("POLYMARKET_BUILDER_PASSPHRASE", "")
    if not (bk and bs and bp):
        log.warning("%sNo builder credentials — auto-redeem disabled%s", C.Y, C.X)
        return None
    builder_config = BuilderConfig(local_builder_creds=BuilderApiKeyCreds(key=bk, secret=bs, passphrase=bp))
    return RelayClient(
        relayer_url="https://relayer-v2.polymarket.com",
        chain_id=137,
        private_key=os.environ["POLYMARKET_PRIVATE_KEY"],
        builder_config=builder_config,
    )


def sell_at_bid(client, token_id: str, shares: float, side_label: str) -> str | None:
    """Venta al mejor bid, mismo estilo que place_45."""
    from py_clob_client.order_builder.constants import SELL
    from py_clob_client.clob_types import OrderArgs, OrderType
    try:
        book = client.get_order_book(token_id)
        if shares < 0.5:
            log.warning(" %s[SELL]%s %s — insufficient shares", C.R, C.X, side_label)
            return None
        bids = book.bids if hasattr(book, "bids") else (getattr(book, "bids", None) or [])
        if not bids:
            log.warning(" %s[SELL]%s %s — no bids", C.R, C.X, side_label)
            return None
        best_bid = float(bids[0].price)
        if best_bid <= 0:
            return None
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
            SESSION_STATS["sells"] += 1
            log.info(" %s[SELL]%s %s %.0f @ %.2f [%s]", C.R, C.X, side_label, shares, best_bid, oid[:12])
            return oid
    except Exception as e:
        err_msg = str(e)[:200]
        SESSION_STATS["errors"].append({"type": "sell", "side": side_label, "error": err_msg})
        log.error(" %s[SELL FAILED]%s %s — %s", C.R, C.X, side_label, err_msg[:80])
        fee_hint = get_fee_rejection_hint(err_msg)
        if fee_hint:
            log.info("  → %s", fee_hint)
        log.debug("[ERROR] sell_at_bid: %s\n%s", e, traceback.format_exc())
    return None


async def redeem_market(relayer, condition_id: str, neg_risk: bool) -> tuple[bool, str | None]:
    """Redeem gasless igual que place_45. Returns (ok, err_code); err_code '429' = rate limit."""
    from web3 import Web3
    from eth_abi import encode
    from py_builder_relayer_client.models import SafeTransaction, OperationType
    if neg_risk:
        NEG_RISK_ADAPTER = "0xd91E80cF2E7be2e162c6513ceD06f1dD0dA35296"
        cond_bytes = bytes.fromhex(condition_id[2:] if condition_id.startswith("0x") else condition_id)
        max_uint = 2**256 - 1
        selector = Web3.keccak(text="redeemPositions(bytes32,uint256[])")[:4]
        params = encode(["bytes32", "uint256[]"], [cond_bytes, [max_uint, max_uint]])
        target = NEG_RISK_ADAPTER
    else:
        cond_bytes = bytes.fromhex(condition_id[2:] if condition_id.startswith("0x") else condition_id)
        selector = Web3.keccak(text="redeemPositions(address,bytes32,bytes32,uint256[])")[:4]
        params = encode(
            ["address", "bytes32", "bytes32", "uint256[]"],
            [USDC_ADDRESS, b"\x00" * 32, cond_bytes, [1, 2]],
        )
        target = CTF_ADDRESS
    calldata = "0x" + (selector + params).hex()
    tx = SafeTransaction(to=target, operation=OperationType.Call, data=calldata, value="0")
    try:
        resp = relayer.execute([tx], "Redeem positions")
        log.info(" %s[REDEEM]%s Sent: %s (1 tx)", C.C, C.X, resp.transaction_id)
        for _ in range(20):
            await asyncio.sleep(REDEEM_STATUS_POLL_INTERVAL)
            status = relayer.get_transaction(resp.transaction_id)
            if isinstance(status, list):
                status = status[0]
            state = status.get("state", "")
            if "CONFIRMED" in state:
                log.info(" %s[REDEEM OK]%s Confirmed", C.C, C.X)
                return True, None
            if "FAILED" in state or "INVALID" in state:
                err = (status.get("errorMsg") or status.get("error") or "unknown")[:55]
                SESSION_STATS["errors"].append({"type": "redeem_failed", "error": err})
                log.error(" %s[REDEEM FAILED]%s — %s", C.C, C.X, err)
                return False, None
        log.warning(" %s[REDEEM]%s Timeout", C.C, C.X)
        return False, None
    except Exception as e:
        err_text = _simple_error(e)
        SESSION_STATS["errors"].append({"type": "redeem", "error": err_text})
        err_code = "429" if err_text.startswith("429:") else None
        if err_code:
            log.warning(" %s[REDEEM]%s — Not possible yet, will retry (próximo ciclo on-chain si activo)", C.C, C.X)
        else:
            log.error(" %s[REDEEM ERROR]%s — %s", C.C, C.X, err_text)
        log.debug("redeem_market: %s\n%s", e, traceback.format_exc())
        return False, err_code


def get_collateral_balance_allowance(client) -> tuple[float, float]:
    """Saldo y allowance USDC en el CLOB (lo que Polymarket ve para ordenar). (balance_usd, allowance_usd)."""
    try:
        from py_clob_client.clob_types import BalanceAllowanceParams, AssetType
        bal = client.get_balance_allowance(
            BalanceAllowanceParams(asset_type=AssetType.COLLATERAL, signature_type=0)
        )
        b = int(bal.get("balance", "0")) / 1e6
        a = int(bal.get("allowance", "0")) / 1e6
        return (b, a)
    except Exception:
        return (-1.0, -1.0)


def check_token_balance(client, token_id: str) -> float:
    """Balance de token CTF vía CLOB (misma wallet que place_45)."""
    from py_clob_client.clob_types import BalanceAllowanceParams, AssetType
    try:
        bal = client.get_balance_allowance(
            BalanceAllowanceParams(asset_type=AssetType.CONDITIONAL, token_id=token_id, signature_type=0)
        )
        return int(bal.get("balance", "0")) / 1e6
    except Exception:
        return 0.0


async def fetch_positions(wallet: str) -> list:
    """Obtener posiciones de nuestra wallet desde Data API."""
    if not wallet:
        return []
    try:
        async with httpx.AsyncClient(timeout=DATA_API_HTTP_TIMEOUT) as c:
            r = await c.get(POSITIONS_URL, params={"user": wallet})
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, list) else []
    except Exception as e:
        log.debug("fetch_positions: %s", e)
        return []


# Diccionario de mercados para redeem (condition_id -> info). Misma lógica que place_45.
_redeem_markets: dict[str, dict] = {}


async def try_redeem_all(client, relayer, wallet: str):
    """Redeem: relayer por defecto; si 429, on-chain y no relayer hasta pasado cooldown (1 h)."""
    global _use_onchain_next_redeem_pass, _onchain_until_ts

    if not wallet:
        return
    positions = await fetch_positions(wallet)
    now_sec = float(time.time())

    # Actualizar diccionario de mercados desde posiciones (solo los que tenemos)
    for pos in positions:
        if SKIP_BTC_15M:
            slug = (pos.get("slug") or pos.get("marketSlug") or "").lower()
            title = (pos.get("title") or "").lower()
            if "btc-updown-15m" in slug or ("bitcoin up or down" in title and "btc-updown-5m" not in slug):
                continue
        cid = pos.get("conditionId") or pos.get("condition_id")
        if not cid:
            continue
        asset = str(pos.get("asset") or pos.get("assetId") or "")
        if not asset:
            continue
        if cid not in _redeem_markets:
            _redeem_markets[cid] = {"redeemed": False, "token_ids": set(), "closed": False, "neg_risk": False, "title": ""}
        _redeem_markets[cid]["token_ids"].add(asset)
        redeemable = pos.get("redeemable", False)
        if isinstance(redeemable, str):
            redeemable = redeemable.strip().lower() in ("true", "1", "yes")
        end_date_raw = pos.get("endDate") or pos.get("end_date")
        end_date_sec = None
        if end_date_raw is not None:
            try:
                end_date_sec = float(end_date_raw)
                if end_date_sec > 1e12:
                    end_date_sec = end_date_sec / 1000.0
            except (TypeError, ValueError):
                pass
        closed = bool(redeemable) or (end_date_sec is not None and end_date_sec < now_sec)
        _redeem_markets[cid]["closed"] = _redeem_markets[cid]["closed"] or closed
        nr = pos.get("negRisk", pos.get("neg_risk", False))
        if isinstance(nr, str):
            nr = nr.strip().lower() in ("true", "1", "yes")
        _redeem_markets[cid]["neg_risk"] = nr
        _redeem_markets[cid]["title"] = (pos.get("title") or pos.get("slug") or "?")[:50]

    now_ts = time.time()
    if _use_onchain_next_redeem_pass or now_ts < _onchain_until_ts:
        if _use_onchain_next_redeem_pass:
            _onchain_until_ts = now_ts + REDEEM_ONCHAIN_COOLDOWN_SECONDS
            log.info(" %s[REDEEM]%s On-chain 1h (%.0f s) — luego relayer", C.C, C.X, REDEEM_ONCHAIN_COOLDOWN_SECONDS)
        _use_onchain_next_redeem_pass = False
        redeemed_list = []
        redeemed_this_run = 0
        for cid, info in list(_redeem_markets.items()):
            if MAX_REDEEMS_PER_RUN and redeemed_this_run >= MAX_REDEEMS_PER_RUN:
                break
            if info.get("redeemed"):
                continue
            if not info.get("closed"):
                continue
            total_bal = sum(check_token_balance(client, tid) for tid in info["token_ids"])
            if total_bal <= 0:
                info["redeemed"] = True
                continue
            title = info.get("title", "?")[:50]
            log.info(" %s[REDEEM]%s %s (balance %.1f) → on-chain", C.C, C.X, title, total_bal)
            try:
                from src.redeem_onchain import redeem_one_market_onchain
                loop = asyncio.get_event_loop()
                ok_onchain, tx_hash, gas_pol = await loop.run_in_executor(
                    None,
                    lambda c=cid, neg=info.get("neg_risk", False): redeem_one_market_onchain(c, neg),
                )
                if ok_onchain:
                    info["redeemed"] = True
                    SESSION_STATS["redemptions"] += 1
                    redeemed_list.append(cid)
                    redeemed_this_run += 1
                    gas_str = f" gas {gas_pol:.4f} POL" if gas_pol else ""
                    log.info(" %s[Redeemed on-chain]%s %s (1 tx)%s", C.C, C.X, title, gas_str)
                else:
                    SESSION_STATS["redeem_failed"] += 1
                    log.warning(" [REDEEM] On-chain falló: %s", title)
            except Exception as e:
                SESSION_STATS["redeem_failed"] += 1
                log.warning(" [REDEEM] On-chain error %s: %s", title, e)
            if RELAYER_DELAY_BETWEEN_REDEEMS > 0:
                await asyncio.sleep(RELAYER_DELAY_BETWEEN_REDEEMS)
        if redeemed_list:
            log.info(" %s[Redeemed %d market(s) on-chain]%s", C.C, len(redeemed_list), C.X)
        current_cids = {pos.get("conditionId") or pos.get("condition_id") for pos in positions if pos.get("conditionId") or pos.get("condition_id")}
        for cid in list(_redeem_markets):
            if _redeem_markets[cid].get("redeemed") and cid not in current_cids:
                del _redeem_markets[cid]
        return

    if not relayer:
        return

    redeemed_list = []
    redeemed_this_run = 0
    tx_this_run = 0
    for cid, info in list(_redeem_markets.items()):
        if MAX_REDEEMS_PER_RUN and redeemed_this_run >= MAX_REDEEMS_PER_RUN:
            log.info(" %s[Redeem]%s límite por pasada (%d), siguiente en %.0fs (0 tx esta pasada)", C.Y, C.X, MAX_REDEEMS_PER_RUN, REDEEM_INTERVAL)
            break
        if info.get("redeemed"):
            continue
        if not info.get("closed"):
            continue
        total_bal = sum(check_token_balance(client, tid) for tid in info["token_ids"])
        if total_bal <= 0:
            info["redeemed"] = True
            continue
        title = info.get("title", "?")[:50]
        log.info(" %s[REDEEM]%s %s (balance %.1f)", C.C, C.X, title, total_bal)
        try:
            tx_this_run += 1
            ok, err_code = await redeem_market(relayer, cid, info.get("neg_risk", False))
            if ok:
                info["redeemed"] = True
                SESSION_STATS["redemptions"] += 1
                redeemed_list.append(cid)
                redeemed_this_run += 1
                log.info(" %s[Redeemed]%s %s (1 tx)", C.C, C.X, title)
            else:
                SESSION_STATS["redeem_failed"] += 1
                if err_code == "429" and AUTO_ONCHAIN_ON_429:
                    _use_onchain_next_redeem_pass = True
                    log.warning(" [REDEEM] Relayer límite diario (429) — próximo ciclo redeem on-chain")
                else:
                    log.info(" %s[Redeem failed]%s %s (1 tx)", C.C, C.X, title)
            if RELAYER_DELAY_BETWEEN_REDEEMS > 0:
                await asyncio.sleep(RELAYER_DELAY_BETWEEN_REDEEMS)
        except Exception as e:
            log.warning("Redeem %s: %s", title, e)
            log.debug(traceback.format_exc())
    if redeemed_list or tx_this_run > 0:
        log.info(" %s[Redeemed %d market(s)]%s (%d tx)", C.C, len(redeemed_list), C.X, tx_this_run)
    # Quitar del diccionario los ya redimidos que ya no tenemos en posiciones
    current_cids = {pos.get("conditionId") or pos.get("condition_id") for pos in positions if pos.get("conditionId") or pos.get("condition_id")}
    for cid in list(_redeem_markets):
        if _redeem_markets[cid].get("redeemed") and cid not in current_cids:
            del _redeem_markets[cid]


async def fetch_activity(user: str, limit=None) -> list:
    """Poll activity?user=...&type=TRADE. limit por defecto ACTIVITY_LIMIT (mas trades por request)."""
    if limit is None:
        limit = ACTIVITY_LIMIT
    try:
        async with httpx.AsyncClient(timeout=DATA_API_HTTP_TIMEOUT) as c:
            r = await c.get(ACTIVITY_URL, params={"user": user, "type": "TRADE", "limit": limit})
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, list) else []
    except Exception as e:
        log.debug("fetch_activity %s: %s", user[:10], e)
        return []


def place_buy(client, asset_id: str, usd_amount: float, label: str,
              trader_price: float | None = None) -> bool:
    """Colocar orden BUY por hasta usd_amount (mejor ask).

    trader_price: precio al que el trader original compró. Si se especifica,
    se aplica slippage guard: si best_ask > trader_price * (1 + COPY_MAX_SLIPPAGE), skip.
    """
    from py_clob_client.order_builder.constants import BUY
    from py_clob_client.clob_types import OrderArgs, OrderType
    try:
        book = client.get_order_book(asset_id)
        asks = book.asks if hasattr(book, "asks") else (getattr(book, "asks", None) or [])
        if not asks:
            log.warning(" %s[BUY]%s %s — no asks", C.G, C.X, label)
            return False
        best_ask = float(asks[0].price)
        if best_ask <= 0:
            return False

        # --- Slippage guard (informed trader filter) ---
        if trader_price and trader_price > 0 and COPY_MAX_SLIPPAGE >= 0:
            max_acceptable = trader_price * (1.0 + COPY_MAX_SLIPPAGE)
            if best_ask > max_acceptable:
                slippage_pct = ((best_ask - trader_price) / trader_price) * 100
                log.info(" %s[SKIP BUY]%s %s — slippage %.1f%% (trader=%.3f, now=%.3f, max=%.3f)",
                         C.Y, C.X, label, slippage_pct, trader_price, best_ask, max_acceptable)
                SESSION_STATS["errors"].append({"type": "skip_slippage", "side": label,
                                                "hint": f"slippage {slippage_pct:.1f}% > {COPY_MAX_SLIPPAGE*100:.0f}%"})
                return False

        # --- Price range guard ---
        if not (COPY_PRICE_MIN <= best_ask <= COPY_PRICE_MAX):
            log.info(" %s[SKIP BUY]%s %s — precio %.3f fuera de rango [%.2f, %.2f]",
                     C.Y, C.X, label, best_ask, COPY_PRICE_MIN, COPY_PRICE_MAX)
            return False

        size = usd_amount / best_ask
        size = max(0.5, min(size, 1000.0))
        size_int = int(round(size))
        if size_int < 1:
            return False
        fee_bps = get_fee_rate_bps(asset_id, client)
        order_args = OrderArgs(
            token_id=asset_id,
            price=best_ask,
            size=float(size_int),
            side=BUY,
            expiration=int(time.time()) + 3600,
            fee_rate_bps=fee_bps,
        )
        signed = client.create_order(order_args)
        result = client.post_order(signed, OrderType.GTD)
        oid = result.get("orderID", result.get("id", ""))
        if oid:
            SESSION_STATS["orders_placed"] += 1
            log.info(" %s[BUY]%s %s ~$%.2f @ %.2f [%s]", C.G, C.X, label, usd_amount, best_ask, oid[:12])
            return True
        SESSION_STATS["orders_failed"] += 1
    except Exception as e:
        SESSION_STATS["orders_failed"] += 1
        hint = _simple_error(e)
        SESSION_STATS["errors"].append({"type": "buy", "error": str(e)[:200], "hint": hint})
        log.error(" %s[BUY FAILED]%s %s — %s", C.G, C.X, label, hint)
        fee_hint = get_fee_rejection_hint(hint)
        if fee_hint:
            log.info("  → %s", fee_hint)
        log.debug("[ERROR] place_buy: %s\n%s", e, traceback.format_exc())
    return False


async def run():
    global redeem_r_requested
    user_addresses = _user_addresses()
    proxy = _proxy_wallet()
    if not user_addresses:
        log.error("COPY_TRADER_USER_ADDRESSES empty")
        return
    if not proxy:
        log.error("No wallet detected for copy_trader. Set COPY_TRADER_PROXY_WALLET or POLYMARKET_PRIVATE_KEY in .env")
        return
    log.info(" %sWallet (copy_trader): %s%s", C.B, proxy, C.X)

    client = init_clob_client()
    relayer = init_relayer()
    # Verificación allowance/balance al arranque (solo lectura API, sin coste)
    clob_bal, clob_allow = get_collateral_balance_allowance(client)
    if clob_bal >= 0 and clob_allow >= 0:
        log.info(" %sBalance (CLOB): $%.2f | Allowance: $%.2f | Reserve: $%.0f min%s", C.B, clob_bal, clob_allow, MIN_WALLET_RESERVE, C.X)
        min_bal = max(5.0, MIN_WALLET_RESERVE)
        min_allow = 5.0
        if clob_bal < min_bal or clob_allow < min_allow:
            log.warning(" %sMinimum to place orders: $%.0f balance + $%.0f allowance (reserve $%.0f). Run: python scripts/approve_allowance.py if needed.%s",
                        C.Y, min_bal, min_allow, MIN_WALLET_RESERVE, C.X)
        else:
            log.info(" %sWallet OK (min $%.0f balance + $5 allowance, reserve $%.0f).%s", C.G, min_bal, MIN_WALLET_RESERVE, C.X)
    log.info("%sCopy-trader active: %d trader(s), redeem %s%s",
             C.B, len(user_addresses), "gasless" if relayer else "desactivado", C.X)
    _start_redeem_r_listener()
    if sys.stdin.isatty():
        log.info(" %sConsola: pulsa **r** para Redeem all.%s", C.Y, C.X)
    copy_usd = _copy_usd_amount()
    if COPY_STRATEGY == "PERCENTAGE":
        log.info(" %sSTRATEGY=%s | TOTAL $%.0f | COPY %s%% -> $%.2f/order (min $%.2f max $%.2f) | max $%.2f/market | POLL %.2fs | REDEEM %ds%s",
                 C.Y, COPY_STRATEGY, COPY_TOTAL_BUDGET, COPY_SIZE, copy_usd, MIN_ORDER_SIZE_USD, MAX_ORDER_SIZE_USD,
                 MAX_POSITION_SIZE_USD, FETCH_INTERVAL, REDEEM_INTERVAL, C.X)
    else:
        log.info(" %sTOTAL $%.0f | COPY %.0f%% max $%.2f/market -> $%.2f | POLL %.2fs | REDEEM %ds (max %s/run) | limit=%s | max_buys=%s | skip_btc_15m=%s%s",
                 C.Y, COPY_TOTAL_BUDGET, COPY_PCT, COPY_MAX_USD_PER_MARKET, copy_usd, FETCH_INTERVAL, REDEEM_INTERVAL,
                 MAX_REDEEMS_PER_RUN or "∞", ACTIVITY_LIMIT, MAX_BUYS_PER_MARKET or "sin limite", SKIP_BTC_15M, C.X)
    log.info(" %s[Informed Trader Filters] min_trade=$%.2f | max_age=%ds | max_slippage=%.0f%% | price=[%.2f,%.2f] | skip_arb=%s%s",
             C.B, COPY_MIN_TRADE_USD, COPY_MAX_AGE_SECONDS, COPY_MAX_SLIPPAGE * 100,
             COPY_PRICE_MIN, COPY_PRICE_MAX, COPY_SKIP_ARB_PATTERN, C.X)
    if PREVIEW_MODE:
        log.info(" PREVIEW MODE: True — no orders or redeem executed, only shows what would be done")

    last_ts_by_user: dict[str, int] = {}
    last_redeem_ts = 0.0
    first_poll_done: dict[str, bool] = {u: False for u in user_addresses}
    buy_count_per_asset: dict[str, int] = {}
    loop_count = 0

    while True:
        if os.path.exists(PAUSE_FILE):
            log.info(" %sPausado (Telegram). Reanudar desde Bots.%s", C.Y, C.X)
            await asyncio.sleep(10)
            continue
        try:
            now = time.time()
            loop_count += 1
            if loop_count % 12 == 0:
                log.info(" %s[copy_trader] ▶ Activo | poll #%d%s", C.G, loop_count, C.X)
            # Balance disponible: mínimo entre límite total y (balance - reserva)
            clob_bal, _ = get_collateral_balance_allowance(client)
            raw_available = max(0.0, clob_bal - MIN_WALLET_RESERVE) if clob_bal >= 0 else 0.0
            available_usd = min(COPY_TOTAL_BUDGET, raw_available)
            # Mapas de posición por mercado/asset para MAX_POSITION_SIZE_USD
            positions_this_cycle = await fetch_positions(proxy) if proxy else []
            position_value_by_cid, asset_to_cid, position_value_by_asset = _position_maps(positions_this_cycle)

            if redeem_r_requested:
                redeem_r_requested = False
                if relayer and proxy:
                    log.info(" %sRedeem all (tecla r)...%s", C.Y, C.X)
                    await try_redeem_all(client, relayer, proxy)
            # --- Redeem periódico ---
            elif relayer and proxy and (float(now) - float(last_redeem_ts)) >= float(REDEEM_INTERVAL):
                last_redeem_ts = now
                if PREVIEW_MODE:
                    log.info(" [PREVIEW] Would run redeem")
                else:
                    await try_redeem_all(client, relayer, proxy)

            # --- Poll activity y ejecutar trades (SELL antes que BUY para seguir su salida rapido) ---
            for user in user_addresses:
                trades = await fetch_activity(user)
                if not trades:
                    continue
                def _ts(t):
                    v = t.get("timestamp")
                    if v is None:
                        return 0
                    try:
                        return int(float(v))
                    except (TypeError, ValueError):
                        return 0
                trades_sorted = sorted(trades, key=_ts)
                if not first_poll_done.get(user):
                    first_poll_done[user] = True
                    max_ts = max(_ts(t) for t in trades_sorted)
                    last_ts_by_user[user] = int(max_ts)
                    log.info(" %sFirst poll %s: only trades after ts=%s%s", C.Y, user[:10], max_ts, C.X)
                new_trades = []
                for t in trades_sorted:
                    ts = int(_ts(t))
                    last_val = last_ts_by_user.get(user, 0)
                    last_val = int(last_val) if last_val is not None else 0
                    if ts <= last_val:
                        continue
                    last_ts_by_user[user] = max(last_val, ts)
                    new_trades.append(t)
                if not new_trades:
                    continue

                # --- Filtro arb-pattern: descartar assets donde el trader compró ambos lados ---
                arb_assets: set[str] = set()
                if COPY_SKIP_ARB_PATTERN:
                    arb_assets = _is_arb_pattern(new_trades)
                    if arb_assets:
                        log.info(" %s[INFORMED FILTER]%s Patrón arb detectado en %d asset(s) — skip",
                                 C.Y, C.X, len(arb_assets))

                # Procesar SELL antes que BUY (prioridad salida)
                sell_first = sorted(new_trades, key=lambda t: (0 if (t.get("side") or "BUY").upper() == "SELL" else 1, _ts(t)))
                for t in sell_first:
                    asset = str(t.get("asset") or t.get("assetId") or "")
                    side = (t.get("side") or "BUY").upper()
                    slug = (t.get("slug") or t.get("title") or "?")[:40]
                    if SKIP_BTC_15M and ("btc-updown-15m" in (slug or "").lower() or "btc-updown-15m" in (str(t.get("title") or "")).lower()):
                        log.debug("Skip %s (BTC 15m, use place_45)", slug)
                        continue
                    if side == "BUY":
                        # --- Filtro: patrón arbitrajista ---
                        if asset in arb_assets:
                            log.debug("Skip BUY %s (arb pattern: trader compró ambos lados)", slug)
                            continue

                        # --- Filtro: tamaño mínimo del trade original ---
                        if COPY_MIN_TRADE_USD > 0:
                            trade_usd = float(t.get("usdcSize") or t.get("tradeSize") or t.get("amount") or 0)
                            if trade_usd > 0 and trade_usd < COPY_MIN_TRADE_USD:
                                log.debug("Skip BUY %s (trade original $%.2f < min $%.2f)",
                                          slug, trade_usd, COPY_MIN_TRADE_USD)
                                continue

                        # --- Filtro: antigüedad del trade ---
                        if COPY_MAX_AGE_SECONDS > 0:
                            trade_ts = _ts(t)
                            age_s = int(time.time()) - trade_ts
                            if age_s > COPY_MAX_AGE_SECONDS:
                                log.debug("Skip BUY %s (trade %ds old > max %ds)",
                                          slug, age_s, COPY_MAX_AGE_SECONDS)
                                continue

                        n = buy_count_per_asset.get(asset, 0)
                        if MAX_BUYS_PER_MARKET and n >= MAX_BUYS_PER_MARKET:
                            log.debug("Skip BUY %s (max %s buys/market)", slug, MAX_BUYS_PER_MARKET)
                            continue
                        usd_amt = _copy_usd_amount()
                        # Cap por posición en el mercado (MAX_POSITION_SIZE_USD)
                        cid = t.get("conditionId") or t.get("condition_id") or asset_to_cid.get(asset)
                        current_in_market = position_value_by_cid.get(cid, 0) if cid else position_value_by_asset.get(asset, 0)
                        room = max(0.0, MAX_POSITION_SIZE_USD - current_in_market)
                        if room < MIN_ORDER_SIZE_USD:
                            log.debug("Skip BUY %s (position cap: room $%.2f < min $%.2f)", slug, room, MIN_ORDER_SIZE_USD)
                            continue
                        usd_amt = min(usd_amt, room)
                        usd_amt = max(MIN_ORDER_SIZE_USD, min(MAX_ORDER_SIZE_USD, usd_amt))
                        if available_usd < usd_amt:
                            log.debug("Skip BUY %s $%.2f (reserve: available $%.2f < $%.2f)", slug, usd_amt, available_usd, usd_amt)
                            continue

                        # Precio original del trader (para slippage guard en place_buy)
                        trader_price: float | None = None
                        try:
                            raw_p = t.get("price") or t.get("tradePrice")
                            if raw_p is not None:
                                trader_price = float(raw_p)
                        except (TypeError, ValueError):
                            pass

                        if PREVIEW_MODE:
                            log.info(" [PREVIEW] Would BUY %s $%.2f (trader_price=%.3f)",
                                     slug, usd_amt, trader_price or 0)
                        else:
                            ok = place_buy(client, asset, usd_amt, slug, trader_price=trader_price)
                            if ok:
                                available_usd -= usd_amt
                                # Actualizar mapa virtual para no superar MAX_POSITION en el mismo ciclo
                                if cid:
                                    position_value_by_cid[cid] = position_value_by_cid.get(cid, 0) + usd_amt
                                position_value_by_asset[asset] = position_value_by_asset.get(asset, 0) + usd_amt
                        if MAX_BUYS_PER_MARKET:
                            buy_count_per_asset[asset] = n + 1
                    elif side == "SELL":
                        my_positions = await fetch_positions(proxy)
                        my_pos = None
                        for p in my_positions:
                            if str(p.get("asset") or p.get("assetId") or "") == asset and float(p.get("size") or 0) >= 0.5:
                                my_pos = p
                                break
                        if my_pos:
                            shares = float(my_pos.get("size") or 0)
                            if PREVIEW_MODE:
                                log.info(" [PREVIEW] Would SELL %s %.0f shares", slug, shares)
                            else:
                                sell_at_bid(client, asset, shares, slug)

            if loop_count > 0 and loop_count % 60 == 0:
                positions = await fetch_positions(proxy) if proxy else []
                next_redeem_s = max(0, float(REDEEM_INTERVAL) - (now - last_redeem_ts)) if relayer and proxy else 0
                _log_session_summary(proxy, positions, loop_count, next_redeem_s)

        except asyncio.CancelledError:
            break
        except Exception as e:
            log.warning("Copy_trader cycle: %s", e)
            log.debug(traceback.format_exc())

        await asyncio.sleep(FETCH_INTERVAL)


def main():
    _write_pid_file()
    atexit.register(_remove_pid_file)
    log.info("%sLog file: %s%s", C.B, LOG_FILE, C.X)
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        log.info("%sStopped by user.%s", C.Y, C.X)
    except Exception as e:
        log.exception("Error fatal: %s", e)
        raise
    finally:
        _remove_pid_file()


if __name__ == "__main__":
    main()
