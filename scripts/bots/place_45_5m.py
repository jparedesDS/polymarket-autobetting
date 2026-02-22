"""
Bot BTC 5m: órdenes 45c en UP y DOWN. Misma lógica que place_45.py pero mercados 5 min.
Config sostenible (reserva + límite exposición). Auto-redeem vía relayer gasless.

Uso: python scripts/bots/place_45_5m.py
"""

import asyncio
import json
import logging
import os
import re as _re_mod
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import httpx

# Raíz del repo y config común (.env cargado una vez en src.config)
_PROJECT_ROOT = Path(__file__).resolve().parent
while _PROJECT_ROOT.name != "scripts":
    _PROJECT_ROOT = _PROJECT_ROOT.parent
sys.path.insert(0, str(_PROJECT_ROOT.parent))

from src.config import (
    PROJECT_ROOT,
    LOG_DIR,
    DATA_DIR,
    PLACE_45_5M_MAX_BUDGET_PER_MARKET as _MAX_BUDGET_ENV,
    PLACE_45_5M_MAX_MARKETS as MAX_MARKETS_EXPOSURE,
    PLACE_45_5M_SHARES_PER_SIDE as SHARES_PER_SIDE_CFG,
    PLACE_45_5M_KELLY_ENABLED as KELLY_ENABLED,
    PLACE_45_5M_KELLY_FRACTION as KELLY_FRACTION,
    PLACE_45_5M_BAIL_PRICE as BAIL_PRICE,
    PLACE_45_5M_TAKER_FEE_AT_BAIL as TAKER_FEE_AT_BAIL,
    PLACE_45_5M_BAIL_BTC_PCT as BAIL_BTC_PCT,
    PLACE_45_5M_P_BOTH_FILL_MODEL as P_BOTH_FILL_MODEL,
    PLACE_45_5M_SESSION_STOP_LOSS_PCT as SESSION_STOP_LOSS_PCT,
    PLACE_45_5M_MIN_BAIL_BID as MIN_BAIL_BID,
    PLACE_45_5M_ONE_LEG_PROFIT_MIN_BID as ONE_LEG_PROFIT_MIN_BID,
    PLACE_45_5M_ONE_LEG_MIN_AGE_SECONDS as ONE_LEG_MIN_AGE_SECONDS,
    PLACE_45_5M_MAX_REDEEMS_PER_RUN as MAX_REDEEMS_PER_RUN,
    PLACE_45_5M_RELAYER_DELAY as RELAYER_DELAY_BETWEEN_REDEEMS,
    PLACE_45_5M_REDEEM_INTERVAL_SECONDS as REDEEM_INTERVAL,
    PLACE_45_5M_LOOP_INTERVAL_SECONDS as LOOP_INTERVAL_SECONDS,
    PLACE_45_5M_BAIL_CHECK_INTERVAL_SECONDS as BAIL_CHECK_INTERVAL_SECONDS,
    PLACE_45_5M_ORDER_SIDES_DELAY_SECONDS as ORDER_SIDES_DELAY_SECONDS,
    PLACE_45_5M_ENTRY_WINDOW_SECONDS as ENTRY_WINDOW_SECONDS,
    PLACE_45_5M_SKIP_FIRST_MARKET as SKIP_FIRST_MARKET,
    PLACE_45_5M_VOLATILITY_FILTER_PCT as VOLATILITY_FILTER_PCT,
    PLACE_45_5M_VOLATILITY_WINDOW_SECONDS as VOLATILITY_WINDOW_SECONDS,
    PLACE_45_5M_REDEEM_STATUS_POLL_INTERVAL as REDEEM_STATUS_POLL_INTERVAL,
    PLACE_45_5M_GAMMA_HTTP_TIMEOUT as GAMMA_HTTP_TIMEOUT,
    PLACE_45_5M_AUTO_ONCHAIN_ON_429 as AUTO_ONCHAIN_ON_429,
    PLACE_45_5M_REDEEM_ONCHAIN_COOLDOWN_SECONDS as REDEEM_ONCHAIN_COOLDOWN_SECONDS,
    PLACE_45_5M_REDEEM_FAILURES_BEFORE_ONCHAIN as REDEEM_FAILURES_BEFORE_ONCHAIN,
    PLACE_45_5M_RELAYER_PENDING_TIMEOUT_SECONDS as RELAYER_PENDING_TIMEOUT_SECONDS,
    PLACE_45_5M_HOURLY_ONCHAIN_SWEEP as HOURLY_ONCHAIN_SWEEP,
    PLACE_45_5M_HOURLY_SWEEP_MINUTE as HOURLY_SWEEP_MINUTE,
    PLACE_45_5M_MIN_WALLET_RESERVE as MIN_WALLET_RESERVE,
    PLACE_45_5M_MIN_CASH_BUFFER as MIN_CASH_BUFFER,
    PLACE_45_5M_AUTO_APPROVE as _CONFIG_AUTO_APPROVE,
    PLACE_45_5M_APPROVAL_CHECK_INTERVAL_SECONDS as APPROVAL_CHECK_INTERVAL_SECONDS,
    PLACE_45_5M_FEE_ADJUST_PCT as FEE_ADJUST_PCT,
    PLACE_45_5M_PAST_MARKETS_WINDOW_SECONDS as PAST_MARKETS_WINDOW_SECONDS,
    TELEGRAM_ALLOWED_CHAT_IDS,
)
from src.bot.colores import C
from src.bot.fee_rate import get_fee_rate_bps, get_fee_rejection_hint
from src.bot.ws_book_feed import WSBookFeed
from src.bot.ws_btc_price_feed import WSBtcPriceFeed
from src.polygon_rpc import get_polygon_w3
from src.utils.alerts import push_alert as _alert
from src.utils.format_currency import format_usd

# --- Logging setup ---
LOG_DIR.mkdir(exist_ok=True)
LOG_FILE = LOG_DIR / f"bot_5m_{datetime.now().strftime('%Y%m%d')}.log"

log = logging.getLogger("place45_5m")
log.setLevel(logging.DEBUG)
log.handlers.clear()

# Console: INFO
ch = logging.StreamHandler()
ch.setLevel(logging.INFO)
ch.setFormatter(logging.Formatter(f"{C.B}%(asctime)s [5m]{C.X} %(message)s", datefmt="%H:%M:%S"))
log.addHandler(ch)

# File: DEBUG
fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
fh.setLevel(logging.DEBUG)
fh.setFormatter(logging.Formatter(
    "%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
))
log.addHandler(fh)

# Propagar loggers de módulos internos al mismo file handler (RTDS, WS book feed, etc.)
for _mod_logger_name in ("src.bot.ws_btc_price_feed", "src.bot.ws_book_feed"):
    _ml = logging.getLogger(_mod_logger_name)
    _ml.setLevel(logging.DEBUG)
    _ml.handlers.clear()
    _ml.addHandler(ch)
    _ml.addHandler(fh)
    _ml.propagate = False

PAUSE_FILE = str(DATA_DIR / "pause_place_45_5m.txt")
GRACEFUL_STOP_FILE = str(DATA_DIR / "place_45_5m_graceful_stop.txt")
PID_FILE = str(DATA_DIR / "place_45_5m.pid")
SESSION_DATA_FILE = DATA_DIR / "session_5m.json"

# Wallet (para resumen USDC.e al salir)
WALLET_ADDRESS = ""

# Session stats
SESSION_STATS = {
    "start": datetime.now().isoformat(),
    "orders_placed": 0,
    "orders_failed": 0,
    "markets_entered": 0,        # mercados donde pusimos ≥1 orden
    "pairs_both_filled": 0,      # UP+DN ambos presentes en el redeem → par completo (+11%)
    "pairs_one_filled": 0,       # solo una leg presente en el redeem
    "bail_outs": 0,
    "one_side_retry_failed": 0,  # veces que retry one-sided falló → orden única cancelada
    "redemptions": 0,
    "redeem_failed": 0,
    "total_cost_estimate": 0.0,
    "total_gain_estimate": 0.0,
    "errors": [],
}

redeem_r_requested = False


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


# --- Config: mercados 5 min (constantes derivadas; el resto viene de src.config) ---
MARKET_INTERVAL = 300  # 5 min
SLUG_PREFIX = "btc-updown-5m"
TOTAL_BUDGET = _MAX_BUDGET_ENV if _MAX_BUDGET_ENV > 0 else 10_000  # 10k = efectivamente sin cap
RESERVE_PCT = 0.20  # Sobreescrito por Kelly: 1 - KELLY_FRACTION * MAX_MARKETS_EXPOSURE
PCT_UP = 0.50
PCT_DOWN = 0.50
PRICE = 0.45
# Precio efectivo para órdenes: desviación por fee (coste post-fee ≈ PRICE). Ver docs/VELOCIDAD_APIS_Y_CONFIG.md.
ORDER_PRICE = round(PRICE * (1.0 - FEE_ADJUST_PCT), 3) if FEE_ADJUST_PCT else PRICE

USABLE_BUDGET = TOTAL_BUDGET * (1 - RESERVE_PCT)
# Apuesta fija por lado: 15 → 15+15 @ 0.45 = $13.50/mercado (cuadrado con reserva y cash buffer)
if SHARES_PER_SIDE_CFG > 0:
    SHARES_UP = SHARES_PER_SIDE_CFG
    SHARES_DOWN = SHARES_PER_SIDE_CFG
    BUDGET_PER_MARKET = round(2 * SHARES_UP * PRICE, 2)  # UP+DN
else:
    BUDGET_PER_MARKET = 10  # Sobreescrito por Kelly si KELLY_ENABLED
    SHARES_UP = max(1, int((BUDGET_PER_MARKET * PCT_UP) / PRICE))
    SHARES_DOWN = max(1, int((BUDGET_PER_MARKET * PCT_DOWN) / PRICE))

_session_start_bal: float = 0.0
_session_stopped: bool = False

GAMMA_URL = "https://gamma-api.polymarket.com"
DATA_API = "https://data-api.polymarket.com"
POSITIONS_URL = f"{DATA_API}/positions"
DATA_API_HTTP_TIMEOUT = 5.0
REF_EPOCH = 1771268400  # epoch anchor (alineado a 5 min)
CTF_ADDRESS = "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045"
USDC_ADDRESS = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
_use_onchain_next_redeem_pass = False
_onchain_until_ts = 0.0
_relayer_consecutive_failures = 0
_redeem_lock: "asyncio.Lock | None" = None


def _update_kelly_from_balance(bal: float) -> None:
    """Recalcula BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN, USABLE_BUDGET, RESERVE_PCT y MIN_WALLET_RESERVE
    con el balance actual (todas las variables adaptadas a Kelly). Si SHARES_PER_SIDE_CFG>0, apuesta fija por lado."""
    global BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN, USABLE_BUDGET, RESERVE_PCT, MIN_WALLET_RESERVE
    if not KELLY_ENABLED or bal <= 0:
        return
    if SHARES_PER_SIDE_CFG > 0:
        BUDGET_PER_MARKET = round(2 * SHARES_PER_SIDE_CFG * PRICE, 2)
        SHARES_UP = SHARES_PER_SIDE_CFG
        SHARES_DOWN = SHARES_PER_SIDE_CFG
    else:
        raw_budget = bal * KELLY_FRACTION
        if _MAX_BUDGET_ENV > 0:
            budget = round(float(_MAX_BUDGET_ENV), 2)
        else:
            budget = max(5.0, min(float(TOTAL_BUDGET), raw_budget))
            budget = round(budget, 2)
        BUDGET_PER_MARKET = budget
        SHARES_UP   = max(1, int((budget * PCT_UP)   / PRICE))
        SHARES_DOWN = max(1, int((budget * PCT_DOWN) / PRICE))
    USABLE_BUDGET = BUDGET_PER_MARKET * MAX_MARKETS_EXPOSURE
    kelly_reserve_pct = max(0.0, 1.0 - KELLY_FRACTION * MAX_MARKETS_EXPOSURE)
    RESERVE_PCT = kelly_reserve_pct
    # Reservas desactivadas: no restar nada del CLOB para entradas
    MIN_WALLET_RESERVE = 0.0


def apply_kelly_sizing(usdc_balance: float) -> tuple[float, int, int]:
    """Calcula BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN con Kelly empírico (5m).
    Si SHARES_PER_SIDE_CFG>0 (ej. 15), apuesta fija 15+15 @ 0.45 = $13.50/mercado.
    """
    if not KELLY_ENABLED or usdc_balance <= 0:
        return (BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN)

    if SHARES_PER_SIDE_CFG > 0:
        budget = round(2 * SHARES_PER_SIDE_CFG * PRICE, 2)
        shares_up = shares_down = SHARES_PER_SIDE_CFG
    else:
        raw_budget  = usdc_balance * KELLY_FRACTION
        if _MAX_BUDGET_ENV > 0:
            budget = round(float(_MAX_BUDGET_ENV), 2)
        else:
            budget = max(5.0, min(float(TOTAL_BUDGET), raw_budget))
            budget = round(budget, 2)
        shares_up   = max(1, int((budget * PCT_UP)   / PRICE))
        shares_down = max(1, int((budget * PCT_DOWN) / PRICE))
    # Variables adaptadas a Kelly: RESERVE_PCT = 1 - f* × N mercados
    global RESERVE_PCT
    RESERVE_PCT = max(0.0, 1.0 - KELLY_FRACTION * MAX_MARKETS_EXPOSURE)

    edge_pct    = ((1.0 - PRICE * 2) / (PRICE * 2)) * 100
    total_exp   = budget * MAX_MARKETS_EXPOSURE
    total_pct   = (total_exp / usdc_balance) * 100 if usdc_balance > 0 else 0

    # Recuperación en bail: (1-bail)*0.95 por slippage, luego taker fee (~1.1% desde feb 2026)
    recovery_gross = (1.0 - BAIL_PRICE) * 0.95
    recovery_net   = recovery_gross * (1.0 - TAKER_FEE_AT_BAIL)
    r_bail         = (recovery_net - PRICE) / PRICE
    ev_trade       = P_BOTH_FILL_MODEL * (edge_pct / 100) + (1.0 - P_BOTH_FILL_MODEL) * r_bail
    ev_col         = C.G if ev_trade > 0 else C.R

    log.info("%s── Kelly 5m ──────────────────────────────────────────%s", C.B, C.X)
    log.info(" Bankroll MetaMask : %s USDC.e", format_usd(usdc_balance))
    log.info(" Kelly f*          : %.0f%% por mercado  (env: PLACE_45_5M_KELLY_FRACTION)", KELLY_FRACTION * 100)
    if SHARES_PER_SIDE_CFG > 0:
        log.info(" Budget/mercado    : %s  (apuesta fija %d+%d @ %s, PLACE_45_5M_SHARES_PER_SIDE)", format_usd(budget), shares_up, shares_down, format_usd(PRICE))
    elif _MAX_BUDGET_ENV > 0:
        log.info(" Budget/mercado    : %s  (fijo, env PLACE_45_5M_MAX_BUDGET_PER_MARKET)", format_usd(budget))
    else:
        log.info(" Budget/mercado    : %s  (= %s × %.0f%%)", format_usd(budget), format_usd(usdc_balance), KELLY_FRACTION * 100)
    log.info(" Exposición total  : %s  (%.0f%% bankroll, %d mercados máx)",
             format_usd(total_exp), total_pct, MAX_MARKETS_EXPOSURE)
    log.info(" Shares UP/DN      : %d + %d @ %s", shares_up, shares_down, format_usd(PRICE))
    log.info(" Edge si ambos     : +%.1f%%  (par completo @ %s)", edge_pct, format_usd(PRICE))
    log.info(" Bail si uno llena : %.1f%%  (vende ~%s neto @ bail=%.2f, taker fee %.2f%%)",
             r_bail * 100, format_usd(recovery_net, decimals=3), BAIL_PRICE, TAKER_FEE_AT_BAIL * 100)
    log.info(" %sE[ROI]/trade      : %+.2f%%  (p_fill=%.0f%% bail=%.2f, fee incl.)%s",
             ev_col, ev_trade * 100, P_BOTH_FILL_MODEL * 100, BAIL_PRICE, C.X)
    log.info("%s─────────────────────────────────────────────────────%s", C.B, C.X)

    return (budget, shares_up, shares_down)


_clob_bal_cache: tuple[float, float] = (-1.0, -1.0)
_clob_bal_cache_ts: float = 0.0
_CLOB_BAL_CACHE_TTL = 8.0  # segundos entre llamadas reales al CLOB

# Caché de get_orders(): la lista de órdenes vivas no cambia en <3s; con 15 mercados
# en cola y ciclo 0.25s podría llamarse 60×/s sin caché → ahora máx 1 llamada real/3s.
_live_orders_cache: list = []
_live_orders_cache_ts: float = 0.0
_LIVE_ORDERS_TTL = 3.0

# Caché de check_token_balance(): 2× por mercado activo cada 0.25s = hasta 32 llamadas/s
# con 4 mercados. TTL 6s reduce a ≤2 llamadas reales/6s por token. Se invalida en
# force=True para forzar refresco después de colocar órdenes.
_token_bal_cache: dict[str, tuple[float, float]] = {}  # token_id → (balance, ts_monotonic)
_TOKEN_BAL_TTL = 6.0
_TOKEN_BAL_CACHE_MAX = 96  # evict más antiguos si superamos (evita crecimiento indefinido en sesiones largas)


async def _get_live_orders(client, force: bool = False) -> list:
    """get_orders() con TTL cache de 3s. Evita llamadas repetidas en el loop de escaneo.
    Si get_orders falla (None): no se sobreescribe la caché con [] para no creer que no hay
    órdenes y provocar dobles entradas o saltos de redeem; se invalida TTL para reintentar pronto.
    """
    global _live_orders_cache, _live_orders_cache_ts
    now_m = time.monotonic()
    if not force and (now_m - _live_orders_cache_ts) < _LIVE_ORDERS_TTL:
        return _live_orders_cache
    res = await asyncio.to_thread(client.get_orders)
    if res is not None:
        _live_orders_cache = list(res)
        _live_orders_cache_ts = now_m
    else:
        # API devolvió None: no guardar [] para no actuar como si no hubiera órdenes
        _live_orders_cache_ts = 0.0
        log.warning("[CACHE] get_orders devolvió None — manteniendo caché anterior (%d órdenes), próximo ciclo reintenta", len(_live_orders_cache))
    return _live_orders_cache


async def get_collateral_balance_allowance(client, force: bool = False) -> tuple[float, float]:
    """Saldo y allowance USDC en el CLOB. TTL=8s para no saturar la API."""
    global _clob_bal_cache, _clob_bal_cache_ts
    now_mono = time.monotonic()
    if not force and (now_mono - _clob_bal_cache_ts) < _CLOB_BAL_CACHE_TTL:
        return _clob_bal_cache
    def _sync():
        from py_clob_client.clob_types import BalanceAllowanceParams, AssetType
        bal = client.get_balance_allowance(
            BalanceAllowanceParams(asset_type=AssetType.COLLATERAL, signature_type=0)
        )
        try:
            raw_b = bal.get("balance", "0")
            raw_a = bal.get("allowance", "0")
            b = int(float(raw_b) if isinstance(raw_b, (int, float)) else float(str(raw_b or "0").replace(",", ""))) / 1e6
            a = int(float(raw_a) if isinstance(raw_a, (int, float)) else float(str(raw_a or "0").replace(",", ""))) / 1e6
        except (TypeError, ValueError):
            b, a = -1.0, -1.0
        return (b, a)
    try:
        result = await asyncio.to_thread(_sync)
        _clob_bal_cache = result
        _clob_bal_cache_ts = now_mono
        return result
    except Exception:
        return (-1.0, -1.0)


def get_usdc_balance(wallet_address: str) -> float:
    """Obtiene saldo USDC.e en Polygon para la wallet (MetaMask EOA)."""
    try:
        from web3 import Web3
        w3 = get_polygon_w3()
        data = "0x70a08231" + wallet_address[2:].zfill(64)
        result = w3.eth.call({"to": Web3.to_checksum_address(USDC_ADDRESS), "data": data})
        return int(result.hex(), 16) / 1e6
    except Exception:
        return -1.0


async def fetch_positions(wallet: str) -> list:
    """Obtener posiciones de la wallet desde Data API. Usa cliente HTTP compartido si existe."""
    if not wallet:
        return []
    try:
        client = _http_client
        if client is None:
            client = httpx.AsyncClient(timeout=DATA_API_HTTP_TIMEOUT)
        try:
            r = await client.get(POSITIONS_URL, params={"user": wallet})
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, list) else []
        finally:
            if client is not _http_client and client is not None:
                await client.aclose()
    except Exception as e:
        log.debug("fetch_positions: %s", e)
        return []


async def fetch_redeemable_from_data_api(wallet_address: str) -> list[dict]:
    """Lista de posiciones redimibles (redeemable=true). Misma fuente que Telegram Redeem Onchain.
    Devuelve [{"conditionId": str, "neg_risk": bool, "slug": str}, ...] por condition_id único.
    """
    if not (wallet_address or wallet_address.strip()):
        return []
    by_condition: dict[str, dict] = {}
    offset = 0
    limit = 500
    timeout = max(15, DATA_API_HTTP_TIMEOUT or 5)
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            while True:
                r = await c.get(
                    POSITIONS_URL,
                    params={"user": wallet_address, "redeemable": "true", "limit": limit, "offset": offset},
                )
                r.raise_for_status()
                positions = r.json()
                if not positions:
                    break
                for pos in positions:
                    cid = (pos.get("conditionId") or pos.get("condition_id") or "").strip()
                    if not cid:
                        continue
                    neg = pos.get("negativeRisk", pos.get("negRisk", False))
                    if cid not in by_condition:
                        by_condition[cid] = {
                            "conditionId": cid,
                            "neg_risk": neg,
                            "slug": (pos.get("slug") or pos.get("eventSlug") or cid[:16])[:60],
                        }
                if len(positions) < limit:
                    break
                offset += limit
                if offset >= 10000:
                    break
                await asyncio.sleep(0.2)
    except Exception as e:
        log.debug("[REDEEM] fetch_redeemable_from_data_api: %s", e)
        return []
    return list(by_condition.values())


def _ask_depth_at(ws_feed, token_id: str, max_price: float) -> float:
    """Suma el volumen total de asks a precio <= max_price en el WS book.

    Devuelve -1.0 si el book está stale/no disponible (no hay datos WS).
    Usado para comprobar liquidez antes de colocar la orden.
    """
    book = ws_feed.get_book(token_id)
    if book is None:
        return -1.0
    try:
        return sum(
            float(a["size"])
            for a in book.get("asks", [])
            if float(a.get("price", "99")) <= max_price
        )
    except (ValueError, TypeError):
        return 0.0


def next_market_timestamps(now_ts: int) -> list[int]:
    """Return [currently_trading, next, after_that] 5m market timestamps."""
    ts = REF_EPOCH
    while ts < now_ts:
        ts += MARKET_INTERVAL
    return [ts - MARKET_INTERVAL, ts, ts + MARKET_INTERVAL]


_mkt_info_cache: dict[str, tuple[dict, float]] = {}
_MKT_INFO_TTL = 20.0  # s — mercados 5m duran 300s, 20s de caché es seguro
_MKT_INFO_CACHE_MAX = 64  # evitar crecimiento indefinido en sesiones largas

# Cliente HTTP compartido (Gamma + Data API): reutiliza conexiones, menos latencia.
_http_client: httpx.AsyncClient | None = None


async def get_market_info(slug: str, force: bool = False) -> dict:
    """Fetch market info from gamma API con caché TTL=20s.

    Un reintento automático en timeout o 5xx para no perder un mercado por un fallo puntual de Gamma.
    """
    now_m = time.monotonic()
    if not force and slug in _mkt_info_cache:
        _cached, _ts = _mkt_info_cache[slug]
        if now_m - _ts < _MKT_INFO_TTL and not _cached.get("closed"):
            return _cached

    # Evitar crecimiento indefinido del caché en sesiones largas
    if len(_mkt_info_cache) >= _MKT_INFO_CACHE_MAX:
        _oldest = min(_mkt_info_cache.items(), key=lambda x: x[1][1])
        _mkt_info_cache.pop(_oldest[0], None)

    last_err: Exception | None = None
    use_client = _http_client
    if use_client is None:
        use_client = httpx.AsyncClient(timeout=GAMMA_HTTP_TIMEOUT)
    try:
        for attempt in range(3):
            try:
                r = await use_client.get(f"{GAMMA_URL}/events", params={"slug": slug})
                r.raise_for_status()
                data = r.json()
                if not data:
                    raise ValueError(f"No event found for slug: {slug}")
                markets = data[0].get("markets") or []
                if not markets:
                    raise ValueError(f"No markets in event for slug: {slug}")
                m = markets[0]
                tokens = json.loads(m["clobTokenIds"]) if isinstance(m["clobTokenIds"], str) else m["clobTokenIds"]
                result = {
                    "up_token": tokens[0],
                    "dn_token": tokens[1],
                    "title": m.get("question", slug),
                    "conditionId": m.get("conditionId", ""),
                    "closed": m.get("closed", False),
                    "neg_risk": m.get("negRisk", False),
                }
                _mkt_info_cache[slug] = (result, time.monotonic())
                return result
            except (httpx.TimeoutException, httpx.ConnectError, httpx.HTTPStatusError) as e:
                last_err = e
                _retryable = isinstance(e, (httpx.TimeoutException, httpx.ConnectError)) or (
                    getattr(e, "response", None) is not None and getattr(e.response, "status_code", 0) >= 500
                )
                if attempt < 2 and _retryable:
                    _wait = 1.0 * (attempt + 1)
                    log.debug(" Gamma API %s para %s — reintento %d/3 en %.1fs", type(e).__name__, slug[:30], attempt + 2, _wait)
                    await asyncio.sleep(_wait)
                    continue
                raise
            except Exception:
                raise
    finally:
        if use_client is not _http_client and use_client is not None:
            await use_client.aclose()
    if last_err:
        raise last_err
    raise ValueError(f"No event found for slug: {slug}")


def _get_private_key() -> str:
    pk = os.getenv("POLYMARKET_PRIVATE_KEY", "").strip()
    if not pk:
        raise SystemExit(
            "[ERROR] POLYMARKET_PRIVATE_KEY no está configurada en el archivo .env\n"
            "        Edita .env y añade tu clave privada (sin 0x)."
        )
    if pk.startswith("0x"):
        pk = pk[2:]
    return pk


def init_clob_client():
    """Initialize py-clob-client SDK."""
    from py_clob_client.client import ClobClient
    from py_clob_client.clob_types import ApiCreds

    pk = _get_private_key()
    client = ClobClient(
        "https://clob.polymarket.com",
        chain_id=137,
        key=pk,
        signature_type=0,
    )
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
    """Initialize builder relayer client for gasless redeems."""
    from py_builder_relayer_client.client import RelayClient
    from py_builder_signing_sdk.config import BuilderConfig, BuilderApiKeyCreds

    bk = os.getenv("POLYMARKET_BUILDER_API_KEY", "")
    bs = os.getenv("POLYMARKET_BUILDER_SECRET", "")
    bp = os.getenv("POLYMARKET_BUILDER_PASSPHRASE", "")
    if not (bk and bs and bp):
        log.warning("%sNo builder credentials — auto-redeem disabled%s", C.Y, C.X)
        return None
    builder_config = BuilderConfig(
        local_builder_creds=BuilderApiKeyCreds(key=bk, secret=bs, passphrase=bp)
    )
    return RelayClient(
        relayer_url="https://relayer-v2.polymarket.com",
        chain_id=137,
        private_key=_get_private_key(),
        builder_config=builder_config,
    )


def _write_pid_file():
    os.makedirs(os.path.dirname(PID_FILE), exist_ok=True)
    with open(PID_FILE, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))


_SESSION_WRITE_INTERVAL = 12.0  # s — no escribir más a menudo (evita I/O cada ciclo)
_last_session_write_ts: float = 0.0
_pre_subscribe_log_ts: dict[str, float] = {}  # slug -> monotonic; throttle "Pre-subscribed WS" a 1/min por slug


def _write_session_data(clob_bal: float) -> None:
    """Escribe el estado de sesión actual a data/session_5m.json para que Telegram lo lea (balance, actividad, últimos errores).
    Escritura atómica (temp + rename). Limitada a cada _SESSION_WRITE_INTERVAL s para no ralentizar el loop.
    """
    global _last_session_write_ts
    now_m = time.monotonic()
    if _last_session_write_ts > 0 and (now_m - _last_session_write_ts) < _SESSION_WRITE_INTERVAL:
        return
    import json as _json
    errs = SESSION_STATS.get("errors", [])
    errs_safe = [
        {"t": e.get("type", "?"), "e": (e.get("error") or e.get("hint") or "")[:80]}
        for e in errs[-15:]
    ]
    n_both_s = SESSION_STATS.get("pairs_both_filled", 0)
    n_one_s = SESSION_STATS.get("pairs_one_filled", 0)
    bails_s = SESSION_STATS.get("bail_outs", 0)
    n_resolved_s = n_both_s + n_one_s + bails_s
    fill_real_s = round(n_both_s / n_resolved_s, 4) if n_resolved_s > 0 else None
    suggested_fill = round(fill_real_s, 2) if fill_real_s is not None else None
    if suggested_fill is not None:
        suggested_fill = max(0.01, min(0.99, suggested_fill))
    payload = {
        "session_start_bal": _session_start_bal,
        "clob_bal": clob_bal,
        "gain_estimate": SESSION_STATS.get("total_gain_estimate", 0.0),
        "ts": time.time(),
        "orders_placed": SESSION_STATS.get("orders_placed", 0),
        "orders_failed": SESSION_STATS.get("orders_failed", 0),
        "bail_outs": bails_s,
        "one_side_retry_failed": SESSION_STATS.get("one_side_retry_failed", 0),
        "redemptions": SESSION_STATS.get("redemptions", 0),
        "redeem_failed": SESSION_STATS.get("redeem_failed", 0),
        "markets_entered": SESSION_STATS.get("markets_entered", 0),
        "pairs_both_filled": n_both_s,
        "pairs_one_filled": n_one_s,
        "p_both_fill_model": P_BOTH_FILL_MODEL,
        "fill_real": fill_real_s,
        "n_resolved": n_resolved_s,
        "suggested_p_both_fill": suggested_fill,
        "errors": errs_safe,
    }
    try:
        SESSION_DATA_FILE.parent.mkdir(exist_ok=True)
        tmp = SESSION_DATA_FILE.with_suffix(".tmp")
        data = _json.dumps(payload)
        for attempt in range(3):
            try:
                tmp.write_text(data, encoding="utf-8")
                tmp.replace(SESSION_DATA_FILE)
                _last_session_write_ts = now_m
                break
            except (PermissionError, OSError) as e:
                if getattr(e, "winerror", None) == 5 or getattr(e, "errno", None) in (5, 13):
                    if attempt < 2:
                        time.sleep(0.15 * (attempt + 1))
                        continue
                raise
    except Exception as e:
        log.warning("[SESSION] Error guardando session_5m.json: %s — Telegram puede mostrar datos desactualizados", str(e)[:100])


def _remove_pid_file():
    try:
        if os.path.exists(PID_FILE):
            os.remove(PID_FILE)
    except Exception as e:
        log.debug("No se pudo eliminar PID file: %s", e)


def _stat_error(entry: dict) -> None:
    """Añade un error a SESSION_STATS con cap de 30 (suficiente para diagnóstico; evita listas enormes)."""
    errs = SESSION_STATS["errors"]
    errs.append(entry)
    if len(errs) > 30:
        del errs[:-30]


async def place_order(client, token_id: str, side_label: str, shares: float, price: float, fee_bps: int | None = None) -> tuple[str | None, str | None]:
    """Place a single limit buy order. Retry x2 en errores de red.
    Returns (order_id, None) on success, (None, error_message) on failure (para diagnosticar one-leg).
    """
    from py_clob_client.order_builder.constants import BUY
    from py_clob_client.clob_types import OrderArgs, OrderType

    expiration = int(time.time()) + 3600
    if fee_bps is None:
        fee_bps = get_fee_rate_bps(token_id, client)
    # Enviar tamaño entero (10, 9, …) para evitar partial fill con decimales (ej. 9.9 vs 10)
    size_send = float(max(1, int(round(shares))))
    order_args = OrderArgs(
        token_id=token_id,
        price=price,
        size=size_send,
        side=BUY,
        expiration=expiration,
        fee_rate_bps=fee_bps,
    )
    _MAX_ATTEMPTS = 3
    last_err = ""
    for _attempt in range(_MAX_ATTEMPTS):
        try:
            # to_thread evita bloquear el event loop (bail, redeem) durante la llamada HTTP al CLOB
            signed = await asyncio.to_thread(client.create_order, order_args)
            result = await asyncio.to_thread(client.post_order, signed, OrderType.GTD)
            oid = result.get("orderID", result.get("id", ""))
            if oid:
                cost = size_send * price
                SESSION_STATS["orders_placed"] += 1
                SESSION_STATS["total_cost_estimate"] += cost
                retry_s = f" (retry {_attempt})" if _attempt else ""
                log.info(" %s[BUY]%s %s %.0f @ %.2f [%s] cost=%s%s",
                         C.G, C.X, side_label, size_send, price, oid[:12], format_usd(cost), retry_s)
                return (oid, None)
            else:
                SESSION_STATS["orders_failed"] += 1
                last_err = "no order ID from CLOB"
                _stat_error({"type": "no_order_id", "side": side_label, "result": str(result)[:200]})
                log.warning(" %s[BUY]%s %s — no order ID", C.G, C.X, side_label)
                return (None, last_err)
        except Exception as e:
            err_msg = _simple_error(e)
            last_err = err_msg
            _retryable = ("error de red" in err_msg or "timeout" in err_msg.lower()
                          or "connection" in err_msg.lower() or "429" in err_msg)
            if _retryable and _attempt < _MAX_ATTEMPTS - 1:
                # 429 → backoff mayor (2s, 2.5s) para no saturar y reducir riesgo one-leg si falla 2ª pata
                _wait = (2.0 + 0.5 * _attempt) if "429" in err_msg else 0.15 * (2 ** _attempt)
                log.debug(" [RETRY %d/%d] %s — %s (%.2fs)", _attempt + 2, _MAX_ATTEMPTS,
                          side_label.strip(), err_msg[:60], _wait)
                await asyncio.sleep(_wait)
                continue
            SESSION_STATS["orders_failed"] += 1
            _stat_error({"type": "place_order", "side": side_label, "error": err_msg,
                         "attempts": _attempt + 1})
            log.error(" %s[BUY FAILED]%s %s — %s", C.G, C.X, side_label, err_msg)
            fee_hint = get_fee_rejection_hint(err_msg)
            if fee_hint:
                log.info("  → %s", fee_hint)
            return (None, err_msg)
    return (None, last_err or "max retries")


def _simple_error(e: Exception, max_len: int = 60) -> str:
    """Mensaje de error accionable para órdenes (400 allowance/balance, 429, red, etc.)."""
    code = getattr(e, "status_code", None)
    raw  = getattr(e, "error_message", None)
    if raw is not None and isinstance(raw, dict):
        msg = raw.get("error") or raw.get("message") or raw.get("msg") or ""
        msg = (msg or "").strip()
    else:
        msg = (raw if isinstance(raw, str) else None) or getattr(e, "message", None) or ""
    if msg:
        msg = msg.split("\n")[0].strip().replace("\r", "")[:80]
    full = (msg + " " + str(e)).lower()
    # Error de red / timeout (PolyApiException status_code=None + "Request exc...")
    if code is None and ("request exc" in full or "connection" in full or "timeout" in full or "network" in full):
        return "error de red — reintentar en próximo ciclo (comprueba conexión y allowance CLOB)"
    if code == 400 or (code is None and "400" in str(e)):
        if "allowance" in full:
            return "400: insufficient allowance — approve USDC.e on Polymarket (Settings → Approve)"
        if "balance" in full or "insufficient" in full:
            return "400: insufficient balance — deposit USDC.e (must be USDC.e, not native USDC)"
        return f"400: {msg or 'bad request'}"
    if code == 429 or "429" in str(e) or "rate limit" in full:
        return "429: rate limit — esperar antes de reintentar"
    if code is not None:
        return f"{code}: {msg or str(e)[:max_len]}"
    return msg or f"{type(e).__name__}: {str(e)[:max_len]}"


def _sell_error_hint(e: Exception) -> str:
    """Mensaje claro para errores de venta (400, 429, allowance CTF, etc.)."""
    err_str = str(e).lower()
    code = getattr(e, "status_code", None)
    raw = getattr(e, "error_message", None)
    if isinstance(raw, dict):
        msg = raw.get("error") or raw.get("message") or raw.get("msg") or ""
    else:
        msg = (raw or getattr(e, "message", None) or str(e)) or ""
    msg = (msg or str(e)).strip()[:80]
    if "not enough balance" in err_str or ("allowance" in err_str and "400" in err_str):
        return ("400: sin allowance CTF para vender — "
                "ejecuta: python scripts/tools/approve_allowance.py  "
                "(CTF.setApprovalForAll necesario para bail-out/SELL)")
    if code == 400 or "400" in str(e):
        return "400: venta rechazada — mercado cerrado, tamaño mínimo o book cambiado"
    if code == 429 or "429" in str(e):
        return "429: rate limit — demasiadas operaciones; reintentar más tarde"
    if msg and "Response" not in str(e):
        return msg
    return "venta rechazada — revisar mercado o book"


def check_ctf_allowance(wallet_address: str) -> bool:
    """Verifica on-chain si el Exchange tiene CTF.setApprovalForAll para esta wallet.
    Necesario para SELL / bail-out. Devuelve True si aprobado, False si no.
    Ejecutar approve_allowance.py si devuelve False.
    """
    _EXCHANGE = "0x4bFb41d5B3570DeFd03C39a9A4D8dE6Bd8B8982E"
    _CTF_ABI  = [{"name": "isApprovedForAll", "type": "function",
                  "inputs": [{"name": "account",  "type": "address"},
                              {"name": "operator", "type": "address"}],
                  "outputs": [{"type": "bool"}], "stateMutability": "view"}]
    try:
        from web3 import Web3
        from src.polygon_rpc import get_polygon_w3
        w3  = get_polygon_w3(timeout=8)
        ctf = w3.eth.contract(address=Web3.to_checksum_address(CTF_ADDRESS), abi=_CTF_ABI)
        return ctf.functions.isApprovedForAll(
            Web3.to_checksum_address(wallet_address),
            Web3.to_checksum_address(_EXCHANGE),
        ).call()
    except Exception as e:
        log.debug("check_ctf_allowance no pudo verificar on-chain: %s", e)
        return False  # No asumir OK si falla RPC — evita decir "CTF OK" y luego fallar SELL


async def sell_at_bid(
    client,
    token_id: str,
    shares: float,
    side_label: str,
    ws_bid: float | None = None,  # bid del WS (evita REST get_order_book, ahorra ~200ms)
) -> str | None:
    """Place a limit SELL al mejor bid.
    Si ws_bid está disponible lo usa directamente (0ms). Si no, fallback a REST (~200ms).
    """
    from py_clob_client.order_builder.constants import SELL
    from py_clob_client.clob_types import OrderArgs, OrderType

    try:
        if shares < 0.5:
            log.warning(" %s[SELL]%s %s — insufficient shares", C.R, C.X, side_label)
            return None

        # 1. Precio bid: WS (instante) → REST (fallback)
        best_bid: float | None = None
        if ws_bid is not None and ws_bid > 0:
            best_bid = ws_bid
            log.debug("[BAIL_SELL] Using WS bid=%.4f for %s (skipped REST book lookup)", ws_bid, side_label)
        else:
            book = await asyncio.to_thread(client.get_order_book, token_id)
            if not book.bids:
                _stat_error({"type": "sell_no_bids", "side": side_label})
                log.warning(" %s[SELL]%s %s — no bids", C.R, C.X, side_label)
                return None
            best_bid = float(book.bids[0].price)

        if best_bid is None or best_bid <= 0:
            log.warning(" %s[SELL]%s %s — invalid bid", C.R, C.X, side_label)
            return None

        # PnL neto: recibimos best_bid * shares * (1 - taker_fee); coste fue PRICE * shares
        pnl_est = (best_bid * (1.0 - TAKER_FEE_AT_BAIL) - PRICE) * shares
        if best_bid < MIN_BAIL_BID:
            log.warning(
                " %s[BAIL TARDÍO]%s %s bid=%.3f < %.2f — mercado casi resuelto. Vendiendo igualmente.",
                C.R, C.X, side_label, best_bid, MIN_BAIL_BID,
            )
        else:
            log.info(" %s[SELL]%s %s %.0f @ %.2f est. PnL %s", C.R, C.X, side_label, shares, best_bid, format_usd(pnl_est, signed=True))
        log.debug("[BAIL_SELL] side=%s shares=%.0f bid=%.4f pnl_est=$%.2f", side_label, shares, best_bid, pnl_est)

        # 2. Crear y enviar orden (fee_rate_bps requerido en mercados 5m desde feb 2026)
        size_int   = max(1, int(round(shares)))
        fee_bps = get_fee_rate_bps(token_id, client)
        order_args = OrderArgs(
            token_id=token_id,
            price=best_bid,
            size=float(size_int),
            side=SELL,
            expiration=int(time.time()) + 300,
            fee_rate_bps=fee_bps,
        )
        signed = await asyncio.to_thread(client.create_order, order_args)
        result = await asyncio.to_thread(client.post_order, signed, OrderType.GTD)
        oid = result.get("orderID", result.get("id", ""))
        if oid:
            SESSION_STATS["total_gain_estimate"] += pnl_est
            log.info(" %s[SELL placed]%s [%s] est. PnL %s", C.R, C.X, oid[:12], format_usd(pnl_est, signed=True))
            return oid
        else:
            _stat_error({"type": "sell_no_order_id", "side": side_label})
            log.warning(" %s[SELL]%s %s — no order ID", C.R, C.X, side_label)
    except Exception as e:
        hint = _sell_error_hint(e)
        _stat_error({"type": "sell", "side": side_label, "error": hint[:200]})
        log.error(" %s[SELL FAILED]%s %s — %s", C.R, C.X, side_label, hint)
        fee_hint = get_fee_rejection_hint(hint)
        if fee_hint:
            log.info("  → %s", fee_hint)
    return None


async def cancel_market_orders(client, token_ids: set):
    """Cancel all live orders for the given token IDs. Reintento 1 vez en fallo de red."""
    for attempt in range(2):
        try:
            orders = await asyncio.to_thread(client.get_orders)
            to_cancel = [o["id"] for o in orders
                      if o.get("status") == "LIVE"
                      and o.get("asset_id") in token_ids
                      and "id" in o]
            if to_cancel:
                await asyncio.to_thread(client.cancel_orders, to_cancel)
                log.info(" %sCancelled %d order(s)%s", C.Y, len(to_cancel), C.X)
            return
        except Exception as e:
            _stat_error({"type": "cancel", "error": str(e)})
            log.error(" Error cancelling: %s", e)
            if attempt == 0 and ("timeout" in str(e).lower() or "connection" in str(e).lower() or "429" in str(e)):
                log.debug(" Reintento cancel sin espera")
                continue
            break


async def _do_bail(client, ws_feed, up_token: str, dn_token: str, token: str, side: str, bal: float) -> bool:
    """Cancel + sell en PARALELO — máxima velocidad de bail-out. Retorna True si la venta se ejecutó."""
    try:
        ws_b = ws_feed.get_best_bid(token)
        await asyncio.gather(
            cancel_market_orders(client, {up_token, dn_token}),
            sell_at_bid(client, token, bal, side, ws_bid=ws_b),
        )
        return True
    except Exception as _e:
        log.error(" %s[BAIL-OUT FALLÓ]%s venta no ejecutada: %s", C.R, C.X, _e)
        return False


async def check_bail_out(
    client,
    ws_feed: WSBookFeed,
    past_markets: dict,
    btc_feed: "WSBtcPriceFeed | None" = None,
    position_cache: "dict[str, dict] | None" = None,
) -> bool:
    """Si un lado supera BAIL_PRICE y el otro no llenó → cancel + sell.
    Retorna True si se ejecutó al menos un bail (para que el caller recalc Kelly/balance).

    Señales (en orden de prioridad):
    0. [ONE-LEG PROFIT] — one-leg detectada y bid >= ONE_LEG_PROFIT_MIN_BID → vender en profit y liberar para siguiente 0.45/0.45
    1. [BAIL-BTC]  — BTC movió >=BAIL_BTC_PCT% contra la posición (RTDS, más adelantada)
    2. [BAIL-OUT]  — ask del lado ganador > BAIL_PRICE (libro CLOB, best_bid_ask push)
    """
    any_bail_done = False
    for ts, info in list(past_markets.items()):
        if info.get("bailed") or info.get("redeemed"):
            continue
        up_token = info.get("up_token", "")
        dn_token = info.get("dn_token", "")
        if not up_token or not dn_token:
            continue
        if info.get("closed"):
            continue

        # ---- Señal 0: One-leg take-profit (detectar antes y vender en profit; listos para siguiente 0.45/0.45) ----
        # Delay: no tratar como one-leg los primeros N s tras entrar (evita vender si la 2ª pata aún está en orden LIVE).
        _entered_at = info.get("entered_at") or 0
        _age_ok = _entered_at > 0 and (time.time() - _entered_at) >= ONE_LEG_MIN_AGE_SECONDS
        if ONE_LEG_PROFIT_MIN_BID > 0 and position_cache and _age_ok:
            cid = (info.get("condition_id") or info.get("conditionId") or "").strip()
            if cid:
                cid_key = _norm_cid(cid)
                ent = position_cache.get(cid_key) or position_cache.get(cid) or {}
                up_s = float(ent.get("up_shares") or 0)
                dn_s = float(ent.get("dn_shares") or 0)
                one_leg_up = up_s >= 0.5 and dn_s < 0.5
                one_leg_dn = dn_s >= 0.5 and up_s < 0.5
                if one_leg_up or one_leg_dn:
                    our_token = up_token if one_leg_up else dn_token
                    side_label = "UP" if one_leg_up else "DN"
                    bal_cached = up_s if one_leg_up else dn_s
                    best_bid = ws_feed.get_best_bid(our_token)
                    # Fallback REST si WS no tiene libro (token recién suscrito o libro vacío)
                    if best_bid is None:
                        try:
                            book = await asyncio.to_thread(client.get_order_book, our_token)
                            bids = getattr(book, "bids", None) or []
                            if bids:
                                b0 = bids[0]
                                best_bid = float(getattr(b0, "price", None) or (b0.get("price") if isinstance(b0, dict) else 0))
                        except Exception:
                            best_bid = None
                    if best_bid is None or best_bid < ONE_LEG_PROFIT_MIN_BID:
                        log.debug(
                            "[ONE-LEG] %s detectado pero no salta: bid=%s (mín %.2f)",
                            side_label, best_bid, ONE_LEG_PROFIT_MIN_BID,
                        )
                    if best_bid is not None and best_bid >= ONE_LEG_PROFIT_MIN_BID:
                        try:
                            up_bal, dn_bal = await asyncio.gather(
                                check_token_balance(client, up_token),
                                check_token_balance(client, dn_token),
                            )
                        except Exception:
                            up_bal, dn_bal = -1, -1
                        if (one_leg_up and up_bal >= 0.5 and dn_bal < 0.5) or (one_leg_dn and dn_bal >= 0.5 and up_bal < 0.5):
                            info["up_bal"] = up_bal
                            info["dn_bal"] = dn_bal
                            info["bailed"] = True
                            SESSION_STATS["bail_outs"] += 1
                            _title_short = info.get("title", "")[:35] or f"ts={ts}"
                            bal_act = up_bal if one_leg_up else dn_bal
                            _alert(
                                f"🟢 [5m] ONE-LEG PROFIT {side_label} {bal_act:.0f}sh @ bid={best_bid:.2f} — {_title_short}",
                                "info", "place_45_5m",
                            )
                            log.info(
                                " %s[ONE-LEG PROFIT]%s Selling %s %.0f @ %.2f (>=%.2f) — siguiente 0.45/0.45",
                                C.G, C.X, side_label, bal_act, best_bid, ONE_LEG_PROFIT_MIN_BID,
                            )
                            bail = await _do_bail(client, ws_feed, up_token, dn_token, our_token, side_label, bal_act)
                            if bail:
                                any_bail_done = True
                            else:
                                info["bailed"] = False
                                SESSION_STATS["bail_outs"] -= 1
                                _alert(f"⚠️ [5m] ONE-LEG PROFIT venta fallida — {_title_short}", "warn", "place_45_5m")
                            continue

        # ---- Señal 1: BTC price via RTDS ----
        btc_bail_triggered = False
        btc_bail_side: str | None = None

        if btc_feed is not None and BAIL_BTC_PCT > 0:
            btc_open = info.get("btc_open_price")
            if btc_open and btc_open > 0:
                btc_current = btc_feed.best_price()
                if btc_current is not None:
                    pct = (btc_current - btc_open) / btc_open * 100.0
                    up_bal_cached = info.get("up_bal", -1)
                    dn_bal_cached = info.get("dn_bal", -1)
                    if up_bal_cached > 0.5 and dn_bal_cached == 0:
                        if pct <= -BAIL_BTC_PCT:
                            btc_bail_triggered = True
                            btc_bail_side = "UP"
                            log.warning(
                                " %s[BAIL-BTC]%s BTC cayó %.2f%% desde apertura ($%.0f→$%.0f) "
                                "— bail UP adelantado (límite=%.1f%%)",
                                C.R, C.X, abs(pct), btc_open, btc_current, BAIL_BTC_PCT,
                            )
                    elif dn_bal_cached > 0.5 and up_bal_cached == 0:
                        if pct >= BAIL_BTC_PCT:
                            btc_bail_triggered = True
                            btc_bail_side = "DN"
                            log.warning(
                                " %s[BAIL-BTC]%s BTC subió %.2f%% desde apertura ($%.0f→$%.0f) "
                                "— bail DN adelantado (límite=%.1f%%)",
                                C.R, C.X, pct, btc_open, btc_current, BAIL_BTC_PCT,
                            )

        # ---- Señal 2: precios CLOB (best_bid_ask push — caché directa sin expirar) ----
        up_ask = ws_feed.get_best_ask(up_token)
        dn_ask = ws_feed.get_best_ask(dn_token)

        clob_bail_needed = (
            (up_ask is not None and up_ask >= BAIL_PRICE) or
            (dn_ask is not None and dn_ask >= BAIL_PRICE)
        )

        if not btc_bail_triggered and not clob_bail_needed:
            continue

        # Par-completo: ambas legs en cartera → ningún bail CLOB aplica.
        # Usar caché para evitar 2 API calls/ciclo durante resolución de pares.
        _up_cached = info.get("up_bal", -1)
        _dn_cached = info.get("dn_bal", -1)
        if not btc_bail_triggered and _up_cached > 0.5 and _dn_cached > 0.5:
            continue  # par completo conocido — no hay bail que ejecutar

        # Balances en paralelo (~200ms → 0ms extra)
        try:
            up_bal, dn_bal = await asyncio.gather(
                check_token_balance(client, up_token),
                check_token_balance(client, dn_token),
            )
        except Exception:
            continue

        # Si ambas legs tienen saldo: par completo — no bail, actualizar caché
        if not btc_bail_triggered and up_bal > 0.5 and dn_bal > 0.5:
            info["up_bal"] = up_bal
            info["dn_bal"] = dn_bal
            continue

        info["up_bal"] = up_bal
        info["dn_bal"] = dn_bal

        bail = False
        _title_short = info.get("title", "")[:35] or f"ts={ts}"

        if btc_bail_triggered:
            if btc_bail_side == "UP" and up_bal >= 0.5:
                info["bailed"] = True  # marcar ANTES del await para evitar double-bail
                SESSION_STATS["bail_outs"] += 1
                _alert(f"🔴 [5m] BAIL-BTC UP {up_bal:.0f}sh — {_title_short} (bail #{SESSION_STATS['bail_outs']})", "warn", "place_45_5m")
                log.info(" %s[BAIL-BTC]%s Selling UP %.0f", C.R, C.X, up_bal)
                bail = await _do_bail(client, ws_feed, up_token, dn_token, up_token, "UP", up_bal)
                if bail:
                    any_bail_done = True
                else:
                    _alert(f"🚨 [5m] BAIL-OUT FALLIDO (UP) — venta no ejecutada para {_title_short}", "error", "place_45_5m")
            elif btc_bail_side == "DN" and dn_bal >= 0.5:
                info["bailed"] = True
                SESSION_STATS["bail_outs"] += 1
                _alert(f"🔴 [5m] BAIL-BTC DN {dn_bal:.0f}sh — {_title_short} (bail #{SESSION_STATS['bail_outs']})", "warn", "place_45_5m")
                log.info(" %s[BAIL-BTC]%s Selling DN %.0f", C.R, C.X, dn_bal)
                bail = await _do_bail(client, ws_feed, up_token, dn_token, dn_token, "DN", dn_bal)
                if bail:
                    any_bail_done = True
                else:
                    _alert(f"🚨 [5m] BAIL-OUT FALLIDO (DN) — venta no ejecutada para {_title_short}", "error", "place_45_5m")

        if not bail and clob_bail_needed:
            if dn_ask is not None and dn_ask >= BAIL_PRICE and dn_bal == 0 and up_bal >= 0.5:
                info["bailed"] = True
                SESSION_STATS["bail_outs"] += 1
                _alert(f"🔴 [5m] BAIL-OUT UP {up_bal:.0f}sh (DN ask={dn_ask:.2f}) — {_title_short}", "warn", "place_45_5m")
                if dn_ask > 0.85:
                    log.warning(" %s[BAIL-OUT TARDÍO]%s DN ask=%.2f — mercado casi resuelto, bid perdedor ~$%.2f",
                                C.R, C.X, dn_ask, max(0.0, 1.0 - dn_ask - 0.03))
                log.info(" %s[BAIL-OUT]%s Selling UP %.0f (DN ask=%.2f>=%.2f)", C.M, C.X, up_bal, dn_ask, BAIL_PRICE)
                bail = await _do_bail(client, ws_feed, up_token, dn_token, up_token, "UP", up_bal)
                if bail:
                    any_bail_done = True
                else:
                    _alert(f"🚨 [5m] BAIL-OUT FALLIDO (UP CLOB) — venta no ejecutada para {_title_short}", "error", "place_45_5m")
            elif up_ask is not None and up_ask >= BAIL_PRICE and up_bal == 0 and dn_bal >= 0.5:
                info["bailed"] = True
                SESSION_STATS["bail_outs"] += 1
                _alert(f"🔴 [5m] BAIL-OUT DN {dn_bal:.0f}sh (UP ask={up_ask:.2f}) — {_title_short}", "warn", "place_45_5m")
                if up_ask > 0.85:
                    log.warning(" %s[BAIL-OUT TARDÍO]%s UP ask=%.2f — mercado casi resuelto, bid perdedor ~$%.2f",
                                C.R, C.X, up_ask, max(0.0, 1.0 - up_ask - 0.03))
                log.info(" %s[BAIL-OUT]%s Selling DN %.0f (UP ask=%.2f>=%.2f)", C.M, C.X, dn_bal, up_ask, BAIL_PRICE)
                bail = await _do_bail(client, ws_feed, up_token, dn_token, dn_token, "DN", dn_bal)
                if bail:
                    any_bail_done = True
                else:
                    _alert(f"🚨 [5m] BAIL-OUT FALLIDO (DN CLOB) — venta no ejecutada para {_title_short}", "error", "place_45_5m")

        if bail and SESSION_STATS["bail_outs"] >= 3 and SESSION_STATS["bail_outs"] % 3 == 0:
            _alert(f"🚨 [5m] Racha de {SESSION_STATS['bail_outs']} bail-outs en esta sesión — considera pausar y revisar", "error", "place_45_5m")

    return any_bail_done


async def redeem_market(
    relayer,
    condition_id: str,
    neg_risk: bool,
    pending_tx_id: str | None = None,
) -> tuple[bool, str | None, str | None]:
    """Redeem resolved positions via gasless relayer.
    Returns (ok, err_code, tx_id).
    - ok=True  → redeemed.
    - err_code='429' → rate limit.
    - tx_id    → si timeout, el ID de la tx en vuelo para verificar en el próximo ciclo.

    Si pending_tx_id se pasa, solo verifica el estado de esa tx sin enviar una nueva.
    Esto evita duplicados cuando el ciclo anterior terminó en timeout.
    """
    from web3 import Web3
    from eth_abi import encode
    from py_builder_relayer_client.models import SafeTransaction, OperationType

    MAX_POLL = 60  # 60 × REDEEM_STATUS_POLL_INTERVAL = ~60 s

    # --- Si hay una tx pendiente del ciclo anterior, verificar primero ---
    if pending_tx_id:
        try:
            status = relayer.get_transaction(pending_tx_id)
            if isinstance(status, list):
                status = status[0]
            state = status.get("state", "")
            if "CONFIRMED" in state:
                log.info(" %s[REDEEM OK]%s Confirmed (tx pendiente: %s)", C.C, C.X, pending_tx_id[:16])
                return True, None, None
            if "FAILED" in state or "INVALID" in state:
                log.warning(" %s[REDEEM]%s tx pendiente fallida (%s) — reintentando", C.C, C.X, pending_tx_id[:16])
                # Caer al flujo normal: enviar nueva tx
            else:
                # Todavía en vuelo — seguir esperando
                log.debug("[REDEEM] tx pendiente aún en %s (%s)", state, pending_tx_id[:16])
                return False, None, pending_tx_id
        except Exception as e:
            log.debug("[REDEEM] No se pudo verificar tx pendiente: %s", e)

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
        tx_id = resp.transaction_id
        log.info(" %s[REDEEM]%s Sent: %s", C.C, C.X, tx_id)

        for _ in range(MAX_POLL):
            await asyncio.sleep(REDEEM_STATUS_POLL_INTERVAL)
            status = relayer.get_transaction(tx_id)
            if isinstance(status, list):
                status = status[0]
            state = status.get("state", "")
            if "CONFIRMED" in state:
                log.info(" %s[REDEEM OK]%s Confirmed", C.C, C.X)
                return True, None, None
            if "FAILED" in state or "INVALID" in state:
                err = status.get("errorMsg", "")[:80]
                _stat_error({"type": "redeem_failed", "error": err})
                log.error(" %s[REDEEM FAILED]%s", C.C, C.X)
                return False, None, None
        # Timeout: guardar tx_id para verificar en el próximo ciclo sin re-enviar
        _stat_error({"type": "redeem_timeout", "error": "timeout"})
        log.warning(" %s[REDEEM]%s Timeout — tx %s en vuelo, verificando próximo ciclo", C.C, C.X, tx_id[:16])
        return False, None, tx_id
    except Exception as e:
        err_str = str(e)
        _stat_error({"type": "redeem", "error": err_str})
        err_code = "429" if "429" in err_str or "rate limit" in err_str.lower() else None
        if err_code:
            log.warning(" %s[REDEEM]%s — Not possible yet, will retry (próximo ciclo on-chain si activo)", C.C, C.X)
        else:
            log.error(" %s[REDEEM ERROR]%s %s", C.C, C.X, err_str[:60])
        return False, err_code, None


async def check_token_balance(client, token_id: str, force: bool = False) -> float:
    """Check CTF token balance via CLOB API (returns shares).

    Incluye TTL cache de 6s y cap de _TOKEN_BAL_CACHE_MAX entradas (evict más antiguos)
    para no crecer indefinidamente y ralentizar el bot en sesiones largas.
    """
    global _token_bal_cache
    now_m = time.monotonic()
    if not force:
        cached = _token_bal_cache.get(token_id)
        if cached is not None and (now_m - cached[1]) < _TOKEN_BAL_TTL:
            return cached[0]
    if len(_token_bal_cache) >= _TOKEN_BAL_CACHE_MAX:
        _oldest = min(_token_bal_cache.items(), key=lambda x: x[1][1])
        _token_bal_cache.pop(_oldest[0], None)
    def _sync():
        from py_clob_client.clob_types import BalanceAllowanceParams, AssetType
        bal = client.get_balance_allowance(
            BalanceAllowanceParams(asset_type=AssetType.CONDITIONAL, token_id=token_id, signature_type=0)
        )
        return int(bal.get("balance", "0")) / 1e6
    try:
        result = await asyncio.to_thread(_sync)
        _token_bal_cache[token_id] = (result, now_m)
        return result
    except Exception:
        return 0.0


async def try_redeem_all(client, relayer, past_markets: dict):
    """Redeem: relayer por defecto; si 429 o N fallos consecutivos, on-chain automático."""
    global _use_onchain_next_redeem_pass, _onchain_until_ts, _relayer_consecutive_failures

    if _redeem_lock is not None and _redeem_lock.locked():
        log.debug("[REDEEM] pasada anterior aún en curso — saltando")
        return

    _lock_ctx = _redeem_lock
    if _lock_ctx is not None:
        await _lock_ctx.acquire()
    try:
        await _try_redeem_all_inner(client, relayer, past_markets)
    finally:
        if _lock_ctx is not None and _lock_ctx.locked():
            _lock_ctx.release()


async def _try_redeem_all_inner(client, relayer, past_markets: dict):
    """Lógica interna de redeem (llamada bajo _redeem_lock).
    Usa la misma fuente que Telegram: Data API redeemable=true, para no depender solo de past_markets/closed.
    """
    global _use_onchain_next_redeem_pass, _onchain_until_ts, _relayer_consecutive_failures

    from src.redeem_onchain import redeem_one_market_onchain

    now_ts = time.time()
    pending = [ts for ts, inf in past_markets.items() if not inf.get("redeemed")]
    wallet_address = (WALLET_ADDRESS or "").strip()
    api_redeemable: list[dict] = []
    if wallet_address:
        api_redeemable = await fetch_redeemable_from_data_api(wallet_address)
        if api_redeemable:
            log.info(" %s[REDEEM]%s Data API: %d mercado(s) redimibles (misma fuente que Telegram)", C.C, C.X, len(api_redeemable))
    log.info(" %s[REDEEM]%s pasada iniciada — %d mercados en past_markets, %d por reclamar",
             C.C, C.X, len(past_markets), len(pending))
    if not pending and not api_redeemable:
        return
    redeemed_condition_ids_this_pass: set[str] = set()
    # Sin relayer (no Builder credentials) → usar siempre on-chain para que los redeems se ejecuten
    use_onchain = (
        _use_onchain_next_redeem_pass
        or now_ts < _onchain_until_ts
        or (relayer is None)
    )
    if use_onchain:
        if _use_onchain_next_redeem_pass:
            _onchain_until_ts = now_ts + REDEEM_ONCHAIN_COOLDOWN_SECONDS
            log.info(" %s[REDEEM]%s On-chain activado (cooldown %ds) — luego relayer", C.C, C.X, REDEEM_ONCHAIN_COOLDOWN_SECONDS)
        elif relayer is None:
            log.debug("[REDEEM] Sin relayer — pasada on-chain (gas POL)")
        _use_onchain_next_redeem_pass = False
        _relayer_consecutive_failures = 0  # reset: se dará otra oportunidad al relayer tras el cooldown
        redeemed = []
        redeemed_this_run = 0
        attempted = 0
        # Ordenar por ts ascendente para reclamar antes los mercados más antiguos (ej. 10:15–10:20)
        for ts, info in sorted(past_markets.items(), key=lambda x: x[0]):
            if MAX_REDEEMS_PER_RUN and redeemed_this_run >= MAX_REDEEMS_PER_RUN:
                break
            if info.get("redeemed"):
                continue
            slug = f"{SLUG_PREFIX}-{ts}"
            market_end_ts = ts + MARKET_INTERVAL
            if not info.get("closed") and now_ts > market_end_ts + 120:
                info["closed"] = True
                log.info(" %s[REDEEM]%s %s forzado closed por tiempo (end+2min)", C.C, C.X, slug)
            if info.get("closed") and info.get("up_token") and info.get("dn_token"):
                mkt = info
            else:
                try:
                    mkt = await get_market_info(slug)
                except Exception:
                    continue
                info["closed"] = mkt["closed"]
                if not mkt["closed"] and now_ts > market_end_ts + 120:
                    info["closed"] = True
                    mkt["closed"] = True
                    log.info(" %s[REDEEM]%s %s forzado closed por tiempo (on-chain, API=False)", C.C, C.X, slug)
                elif not mkt["closed"]:
                    continue
            up_bal, dn_bal = await asyncio.gather(
                check_token_balance(client, mkt["up_token"]),
                check_token_balance(client, mkt["dn_token"]),
            )
            if up_bal <= 0 and dn_bal <= 0:
                info["redeemed"] = True
                continue
            # Solo clasificar FILL (PAR COMPLETO / SINGLE LEG) en mercados donde nosotros entramos
            if info.get("we_entered") and not info.get("bailed") and not info.get("fill_classified"):
                info["fill_classified"] = True
                if up_bal > 0 and dn_bal > 0:
                    SESSION_STATS["pairs_both_filled"] += 1
                    log.info(" [FILL] PAR COMPLETO — UP=%.1f DN=%.1f (%s)", up_bal, dn_bal,
                             mkt.get("title", slug)[:40])
                else:
                    SESSION_STATS["pairs_one_filled"] += 1
                    filled_side = "UP" if up_bal > 0 else "DN"
                    log.info(" [FILL] SINGLE LEG — solo %s llenó (%.1f shares)", filled_side, max(up_bal, dn_bal))
            cost_est = (up_bal + dn_bal) * PRICE
            gain_est = max(up_bal, dn_bal) * 1.0 - cost_est
            log.info(" %s[REDEEM]%s %s (UP=%.1f, DN=%.1f) est. gain=$%.2f → on-chain",
                     C.C, C.X, mkt.get("title", slug)[:50], up_bal, dn_bal, gain_est)
            cond_id_oc = mkt.get("conditionId") or mkt.get("condition_id") or info.get("condition_id", "")
            if not cond_id_oc:
                log.warning(" [REDEEM] condition_id vacío para %s — saltando (on-chain)", slug)
                continue
            attempted += 1
            try:
                loop = asyncio.get_running_loop()
                ok_onchain, tx_hash, gas_pol = await loop.run_in_executor(
                    None,
                    lambda cid=cond_id_oc, neg=mkt.get("neg_risk", False): redeem_one_market_onchain(cid, neg),
                )
                if ok_onchain:
                    SESSION_STATS["redemptions"] += 1
                    SESSION_STATS["total_gain_estimate"] += gain_est
                    info["redeemed"] = True
                    redeemed_condition_ids_this_pass.add((cond_id_oc or "").strip())
                    redeemed.append(ts)
                    redeemed_this_run += 1
                    gas_str = f" gas {gas_pol:.4f} POL" if gas_pol else ""
                    log.info(" %s[REDEEM on-chain]%s gain=$%.2f%s (1 tx)", C.C, C.X, gain_est, gas_str)
                    _tot = SESSION_STATS["total_gain_estimate"]
                    _roi = (100.0 * _tot / _session_start_bal) if _session_start_bal > 0 else 0.0
                    _alert(
                        f"✅ Redeem +${gain_est:.2f} | Sesión: +${_tot:.2f} (ROI +{_roi:.1f}%)",
                        "gain", "place_45_5m",
                    )
                else:
                    SESSION_STATS["redeem_failed"] += 1
                    log.warning(" [REDEEM] On-chain falló para este mercado — se reintentará en la próxima pasada")
                    _alert(f"⚠️ Redeem on-chain falló (est. ${gain_est:.2f}). Se reintentará en la próxima pasada.", "warn", "place_45_5m")
            except Exception as e:
                SESSION_STATS["redeem_failed"] += 1
                log.warning(" [REDEEM] On-chain error: %s — se reintentará en la próxima pasada", e)
                _alert(f"Redeem on-chain falló: {str(e)[:120]}", "error", "place_45_5m")
            if RELAYER_DELAY_BETWEEN_REDEEMS > 0:
                await asyncio.sleep(RELAYER_DELAY_BETWEEN_REDEEMS)
        if redeemed:
            log.info(" %s[Redeemed %d market(s) on-chain]%s", C.C, len(redeemed), C.X)
        elif attempted > 0:
            log.info(" %s[Redeem pass (on-chain): 0 ok]%s (%d tx)", C.C, C.X, attempted)

    # Relayer disponible: redeem gasless
    redeemed = []
    _pass_had_failure = False
    if not relayer:
        # Sin relayer: igualmente intentar redeem por Data API (misma fuente que Telegram)
        pass
    else:
        redeemed_this_run = 0
        # Ordenar por ts ascendente para no dejar antiguos sin reclamar
        for ts, info in sorted(past_markets.items(), key=lambda x: x[0]):
            if MAX_REDEEMS_PER_RUN and redeemed_this_run >= MAX_REDEEMS_PER_RUN:
                log.info(" %s[REDEEM]%s límite por pasada (%d), resto en siguiente ciclo", C.Y, C.X, MAX_REDEEMS_PER_RUN)
                break
            if info.get("redeemed"):
                continue

            slug = f"{SLUG_PREFIX}-{ts}"

            # Fallback temporal: si ya pasaron 2 min desde el cierre esperado, forzar closed=True
            # sin depender del Gamma API (que puede tardar 15-60 min en actualizarse)
            market_end_ts = ts + MARKET_INTERVAL
            if not info.get("closed") and now_ts > market_end_ts + 120:
                info["closed"] = True
                log.info(" %s[REDEEM]%s %s forzado closed por tiempo (end+2min)", C.C, C.X, slug)

            if info.get("closed") and info.get("up_token") and info.get("dn_token"):
                mkt = info
            else:
                try:
                    mkt = await get_market_info(slug)
                except Exception as e:
                    log.debug("[REDEEM] get_market_info %s: %s", slug, e)
                    continue
                info["closed"] = mkt["closed"]
                # Cuello de botella: API puede tardar 15–60 min en closed=True. Si ya pasó end+2min, forzar y reclamar (evitar bloqueo).
                if not mkt["closed"] and now_ts > market_end_ts + 120:
                    info["closed"] = True
                    mkt["closed"] = True
                    log.info(" %s[REDEEM]%s %s forzado closed por tiempo (API=False) → redeem", C.C, C.X, slug)
                elif not mkt["closed"]:
                    log.info(" %s[REDEEM]%s skip %s: API closed=False (esperar o forzar en próximo ciclo)",
                             C.C, C.X, slug)
                    continue

            up_bal, dn_bal = await asyncio.gather(
                check_token_balance(client, mkt["up_token"]),
                check_token_balance(client, mkt["dn_token"]),
            )

            if up_bal <= 0 and dn_bal <= 0:
                info["redeemed"] = True
                log.debug("[REDEEM] skip %s: sin posiciones (UP=0 DN=0)", slug)
                continue

            # --- Clasificación de fills solo en mercados donde nosotros entramos ---
            if info.get("we_entered") and not info.get("bailed") and not info.get("fill_classified"):
                info["fill_classified"] = True
                if up_bal > 0 and dn_bal > 0:
                    SESSION_STATS["pairs_both_filled"] += 1
                    log.info(" [FILL] PAR COMPLETO — UP=%.1f DN=%.1f (%s)", up_bal, dn_bal,
                             mkt.get("title", slug)[:40])
                else:
                    SESSION_STATS["pairs_one_filled"] += 1
                    filled_side = "UP" if up_bal > 0 else "DN"
                    log.info(" [FILL] SINGLE LEG — solo %s llenó (%.1f shares)", filled_side, max(up_bal, dn_bal))

            cost_est = (up_bal + dn_bal) * PRICE
            gain_est = max(up_bal, dn_bal) * 1.0 - cost_est
            log.info(" %s[REDEEM]%s %s (UP=%.1f, DN=%.1f) est. gain=$%.2f",
                     C.C, C.X, mkt.get("title", slug)[:50], up_bal, dn_bal, gain_est)

            cond_id = mkt.get("conditionId") or mkt.get("condition_id") or info.get("condition_id", "")
            if not cond_id:
                log.warning(" [REDEEM] condition_id vacío para %s — saltando", slug)
                continue

            # Si la tx del relayer lleva demasiado tiempo pendiente → fallback on-chain (no dejar dinero colgado)
            try_onchain_fallback = False
            pending_tx = info.get("pending_tx_id")
            pending_ts = info.get("pending_tx_ts") or 0
            if pending_tx and (now_ts - pending_ts) >= RELAYER_PENDING_TIMEOUT_SECONDS:
                info.pop("pending_tx_id", None)
                info.pop("pending_tx_ts", None)
                try_onchain_fallback = True
                log.info(" %s[REDEEM]%s %s tx relayer pendiente >%ds — fallback on-chain", C.C, C.X, slug, RELAYER_PENDING_TIMEOUT_SECONDS)

            if not try_onchain_fallback:
                ok, err_code, new_tx_id = await redeem_market(
                    relayer, cond_id, mkt.get("neg_risk", False),
                    pending_tx_id=pending_tx,
                )
                if ok:
                    SESSION_STATS["redemptions"] += 1
                    SESSION_STATS["total_gain_estimate"] += gain_est
                    info["redeemed"] = True
                    redeemed_condition_ids_this_pass.add((cond_id or "").strip())
                    info.pop("pending_tx_id", None)
                    info.pop("pending_tx_ts", None)
                    redeemed.append(ts)
                    redeemed_this_run += 1
                    _relayer_consecutive_failures = 0  # reset en éxito
                    log.info(" %s[REDEEM OK]%s gain=$%.2f | total est=$%.2f", C.C, C.X, gain_est, SESSION_STATS["total_gain_estimate"])
                    _tot = SESSION_STATS["total_gain_estimate"]
                    _roi = (100.0 * _tot / _session_start_bal) if _session_start_bal > 0 else 0.0
                    _alert(
                        f"✅ Redeem +${gain_est:.2f} | Sesión: +${_tot:.2f} (ROI +{_roi:.1f}%)",
                        "gain", "place_45_5m",
                    )
                elif new_tx_id:
                    info["pending_tx_id"] = new_tx_id
                    info["pending_tx_ts"] = now_ts
                    log.debug("[REDEEM] tx pendiente guardado: %s", new_tx_id[:20])
                else:
                    info.pop("pending_tx_id", None)
                    info.pop("pending_tx_ts", None)
                    _pass_had_failure = True
                    if err_code == "429" and AUTO_ONCHAIN_ON_429:
                        _use_onchain_next_redeem_pass = True
                        _relayer_consecutive_failures = 0
                        log.warning(" [REDEEM] Relayer límite diario (429) — fallback on-chain este mercado")
                    else:
                        log.warning(" [5m][REDEEM] fallo relayer (err=%s) — fallback on-chain este mercado", err_code or "unknown")
                    try_onchain_fallback = True

            # Fallback on-chain por mercado: relayer no entregó (pendiente demasiado o fallo) → reclamar siempre
            if try_onchain_fallback:
                log.info(" %s[REDEEM]%s %s (UP=%.1f, DN=%.1f) est. gain=$%.2f → on-chain (fallback)",
                         C.C, C.X, mkt.get("title", slug)[:50], up_bal, dn_bal, gain_est)
                try:
                    loop = asyncio.get_running_loop()
                    ok_onchain, tx_hash, gas_pol = await loop.run_in_executor(
                        None,
                        lambda cid=cond_id, neg=mkt.get("neg_risk", False): redeem_one_market_onchain(cid, neg),
                    )
                    if ok_onchain:
                        SESSION_STATS["redemptions"] += 1
                        SESSION_STATS["total_gain_estimate"] += gain_est
                        info["redeemed"] = True
                        redeemed_condition_ids_this_pass.add((cond_id or "").strip())
                        redeemed.append(ts)
                        redeemed_this_run += 1
                        _relayer_consecutive_failures = 0
                        gas_str = f" gas {gas_pol:.4f} POL" if gas_pol else ""
                        log.info(" %s[REDEEM on-chain fallback]%s gain=$%.2f%s", C.C, C.X, gain_est, gas_str)
                        _tot = SESSION_STATS["total_gain_estimate"]
                        _roi = (100.0 * _tot / _session_start_bal) if _session_start_bal > 0 else 0.0
                        _alert(
                            f"✅ Redeem +${gain_est:.2f} (on-chain) | Sesión: +${_tot:.2f} (ROI +{_roi:.1f}%)",
                            "gain", "place_45_5m",
                        )
                    else:
                        SESSION_STATS["redeem_failed"] += 1
                        log.warning(" [REDEEM] On-chain fallback falló para %s — se reintentará en la próxima pasada", slug)
                        _alert(f"⚠️ Redeem on-chain fallback falló (est. ${gain_est:.2f}). Se reintentará en la próxima pasada.", "warn", "place_45_5m")
                except Exception as e:
                    SESSION_STATS["redeem_failed"] += 1
                    log.warning(" [REDEEM] On-chain fallback error: %s — se reintentará en la próxima pasada", e)
                    _alert(f"Redeem on-chain fallback falló: {str(e)[:120]}", "error", "place_45_5m")

            if RELAYER_DELAY_BETWEEN_REDEEMS > 0:
                await asyncio.sleep(RELAYER_DELAY_BETWEEN_REDEEMS)

        # Actualizar contador de fallos consecutivos (1 incremento por pasada)
        if _pass_had_failure and not redeemed:
            _relayer_consecutive_failures += 1
            if (REDEEM_FAILURES_BEFORE_ONCHAIN > 0
                    and _relayer_consecutive_failures >= REDEEM_FAILURES_BEFORE_ONCHAIN
                    and AUTO_ONCHAIN_ON_429):
                _use_onchain_next_redeem_pass = True
                _relayer_consecutive_failures = 0
                log.warning(
                    " [5m][REDEEM] %d pasadas fallidas relayer — cambiando a on-chain (cooldown %ds)",
                    REDEEM_FAILURES_BEFORE_ONCHAIN, REDEEM_ONCHAIN_COOLDOWN_SECONDS,
                )
                _alert(f"⚠️ [5m] Relayer falló {REDEEM_FAILURES_BEFORE_ONCHAIN} pasadas seguidas — redeem on-chain activado", "warn", "place_45_5m")
        elif redeemed:
            _relayer_consecutive_failures = 0

        if redeemed:
            log.info(" %s[Redeemed %d market(s)]%s", C.C, len(redeemed), C.X)

    # Pase rescate: Data API redeemable=true (misma fuente que Telegram). Redime on-chain lo no cubierto por past_markets.
    if api_redeemable:
        loop = asyncio.get_running_loop()
        catchup_done = 0
        for item in api_redeemable:
            cid = (item.get("conditionId") or "").strip()
            if not cid or cid in redeemed_condition_ids_this_pass:
                continue
            if MAX_REDEEMS_PER_RUN and catchup_done >= MAX_REDEEMS_PER_RUN:
                log.info(" %s[REDEEM catch-up]%s límite por pasada (%d), resto en siguiente ciclo", C.Y, C.X, MAX_REDEEMS_PER_RUN)
                break
            slug_short = (item.get("slug") or cid[:16])[:50]
            try:
                ok_c, tx_h, gas_p = await loop.run_in_executor(
                    None,
                    lambda cid=cid, neg=item.get("neg_risk", False): redeem_one_market_onchain(cid, neg),
                )
                if ok_c:
                    redeemed_condition_ids_this_pass.add(cid)
                    catchup_done += 1
                    SESSION_STATS["redemptions"] += 1
                    gas_s = f" gas {gas_p:.4f} POL" if gas_p else ""
                    log.info(" %s[REDEEM catch-up Data API]%s %s OK%s", C.C, C.X, slug_short, gas_s)
                    # Marcar en past_markets si existe este condition_id
                    for _ts, _inf in past_markets.items():
                        if (_inf.get("condition_id") or "").strip() == cid:
                            _inf["redeemed"] = True
                            break
                else:
                    log.warning(" [REDEEM catch-up] %s falló — reintento en próxima pasada", slug_short)
            except Exception as e:
                log.warning(" [REDEEM catch-up] %s error: %s — reintento en próxima pasada", slug_short, e)
            if RELAYER_DELAY_BETWEEN_REDEEMS > 0:
                await asyncio.sleep(RELAYER_DELAY_BETWEEN_REDEEMS)
        if catchup_done:
            log.info(" %s[Redeemed %d market(s) catch-up Data API]%s", C.C, catchup_done, C.X)


async def _run_onchain_sweep_only(client, wallet_address: str, past_markets: dict) -> int:
    """Barrido on-chain: Data API redeemable=true → redeem_one_market_onchain por cada uno.
    Devuelve número de mercados redimidos. Usar bajo _redeem_lock (ej. barrido horario).
    """
    from src.redeem_onchain import redeem_one_market_onchain
    if not (wallet_address or wallet_address.strip()):
        return 0
    api_redeemable = await fetch_redeemable_from_data_api(wallet_address)
    if not api_redeemable:
        return 0
    loop = asyncio.get_running_loop()
    done = 0
    for item in api_redeemable:
        if MAX_REDEEMS_PER_RUN and done >= MAX_REDEEMS_PER_RUN:
            log.info(" %s[REDEEM barrido]%s límite por pasada (%d)", C.Y, C.X, MAX_REDEEMS_PER_RUN)
            break
        cid = (item.get("conditionId") or "").strip()
        if not cid:
            continue
        slug_short = (item.get("slug") or cid[:16])[:50]
        try:
            ok_c, tx_h, gas_p = await loop.run_in_executor(
                None,
                lambda cid=cid, neg=item.get("neg_risk", False): redeem_one_market_onchain(cid, neg),
            )
            if ok_c:
                done += 1
                SESSION_STATS["redemptions"] += 1
                gas_s = f" gas {gas_p:.4f} POL" if gas_p else ""
                log.info(" %s[REDEEM barrido on-chain]%s %s OK%s", C.C, C.X, slug_short, gas_s)
                for _ts, _inf in past_markets.items():
                    if (_inf.get("condition_id") or "").strip() == cid:
                        _inf["redeemed"] = True
                        break
            else:
                log.warning(" [REDEEM barrido] %s falló", slug_short)
        except Exception as e:
            log.warning(" [REDEEM barrido] %s error: %s", slug_short, e)
        if RELAYER_DELAY_BETWEEN_REDEEMS > 0:
            await asyncio.sleep(RELAYER_DELAY_BETWEEN_REDEEMS)
    return done


SUMMARY_SEP = "======================================================="

_ANSI_RE = _re_mod.compile(r'\x1b\[[0-9;]*m')
_BOX_W   = 72   # visible chars between │ and │ (encuadra Órdenes + One-side retry)
_last_summary_error_count = 0


def _box_line(text: str) -> str:
    """Pad text (may contain ANSI codes) to _BOX_W visible chars, then reset."""
    vis = len(_ANSI_RE.sub('', text))
    return text + C.X + ' ' * max(0, _BOX_W - vis)


def _bl(text: str) -> None:
    """Log one content line inside the summary box."""
    log.info("%s│%s│%s", C.B, _box_line(text), C.B + C.X)


def _short_market_title(title: str) -> str:
    """Extrae solo el horario del título. Ej: '1:15PM-1:30PM'."""
    m = _re_mod.search(r"\d{1,2}:\d{2}[AP]M[-–]\d{1,2}:\d{2}[AP]M", title)
    return m.group(0) if m else title[:30]


def _merge_positions(positions: list, slug_prefix: str = "btc-updown-5m") -> list[dict]:
    """Agrupa posiciones UP+DN del mismo mercado. Filtra por slug_prefix (solo 5m)."""
    by_cid: dict[str, dict] = {}
    for p in positions:
        # Filtrar: solo mercados cuyo slug empiece por slug_prefix
        mslug = (p.get("marketSlug") or p.get("market_slug") or p.get("slug") or "").lower()
        if slug_prefix and not mslug.startswith(slug_prefix):
            continue
        cid = p.get("conditionId") or p.get("condition_id") or p.get("asset", "")
        if cid not in by_cid:
            by_cid[cid] = {
                "title": p.get("title") or p.get("slug") or "?",
                "shares": 0.0,
                "value":  0.0,
            }
        by_cid[cid]["shares"] += float(p.get("size") or 0)
        by_cid[cid]["value"]  += _position_value_usd(p)
    return list(by_cid.values())


def _tokens_for_markets_with_position(past_markets: dict, pos_cache: dict[str, dict]) -> list[str]:
    """Tokens WS a los que suscribirse: solo mercados donde tenemos posición (bail + línea de ciclo)."""
    out: list[str] = []
    for info in past_markets.values():
        cid = (info.get("conditionId") or info.get("condition_id") or "").strip()
        if not cid:
            continue
        data = pos_cache.get(cid, {})
        if (data.get("up_shares") or 0) + (data.get("dn_shares") or 0) <= 0:
            continue
        if info.get("up_token"):
            out.append(info["up_token"])
        if info.get("dn_token"):
            out.append(info["dn_token"])
    return out


def _norm_cid(cid: str) -> str:
    """Clave única para condition_id (evita fallos de lookup por 0x / mayúsculas)."""
    s = (cid or "").strip()
    return s.lower() if s else ""


def _build_cycle_line_position_cache(positions: list, past_markets: dict, slug_prefix: str = "btc-updown-5m") -> dict[str, dict]:
    """Construye cache cid -> { up_shares, dn_shares, value } para la línea de ciclo (nuestras posiciones por mercado)."""
    cid_to_tokens: dict[str, tuple[str, str]] = {}
    for info in past_markets.values():
        cid = (info.get("conditionId") or info.get("condition_id") or "").strip()
        up_tok = info.get("up_token", "")
        dn_tok = info.get("dn_token", "")
        if cid and (up_tok or dn_tok):
            cid_to_tokens[_norm_cid(cid)] = (up_tok, dn_tok)
    out: dict[str, dict] = {}
    for p in positions:
        mslug = (p.get("marketSlug") or p.get("market_slug") or p.get("slug") or "").lower()
        if slug_prefix and not mslug.startswith(slug_prefix):
            continue
        cid = (p.get("conditionId") or p.get("condition_id") or "").strip()
        cid_key = _norm_cid(cid)
        if cid_key not in cid_to_tokens:
            continue
        up_tok, dn_tok = cid_to_tokens[cid_key]
        asset = (p.get("assetId") or p.get("asset") or p.get("tokenID") or "").strip()
        size = float(p.get("size") or 0)
        val = _position_value_usd(p)
        if cid_key not in out:
            out[cid_key] = {"up_shares": 0.0, "dn_shares": 0.0, "value": 0.0}
        if asset == up_tok:
            out[cid_key]["up_shares"] += size
            out[cid_key]["value"] += val
        elif asset == dn_tok:
            out[cid_key]["dn_shares"] += size
            out[cid_key]["value"] += val
    return out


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


def _sect(label: str = "") -> None:
    """Imprime un separador de sección dentro de la caja."""
    if label:
        fill = "─── " + label + " " + "─" * max(0, _BOX_W - len(label) - 5)
    else:
        fill = "─" * _BOX_W
    log.info("%s├%s┤%s", C.B, fill, C.X)


def _log_session_summary(wallet_address: str = "", positions: list | None = None,
                          loop_count: int = 0, next_redeem_s: float = 0):
    global _last_summary_error_count
    from datetime import datetime, timezone, timedelta
    positions  = positions or []
    merged     = _merge_positions(positions)
    n_mkts     = len(merged)
    usdc       = get_usdc_balance(wallet_address) if wallet_address else -1
    pos_val    = sum(m["value"] for m in merged)
    total      = (usdc + pos_val) if usdc >= 0 else pos_val

    try:
        from src.bot.balance_log import update_bot_balance
        update_bot_balance("place_45_5m", usdc if usdc >= 0 else None, total, len(positions))
    except Exception:
        pass

    now_dt  = datetime.now(timezone(timedelta(hours=1)))
    ts_str  = now_dt.strftime("%d %b %Y · %H:%M")
    # Prefijo "─── SESSION SUMMARY [5m] · " + ts_str + " " = 30 + len(ts_str); dashes hasta _BOX_W
    top_fill = f"─── SESSION SUMMARY [5m] · {ts_str} " + "─" * max(0, _BOX_W - 30 - len(ts_str))

    log.info("")
    log.info("%s┌%s┐%s", C.B, top_fill, C.X)

    # ── BALANCE ─────────────────────────────────────────────────────────────
    _sect("Balance")
    usdc_str  = format_usd(usdc) if usdc >= 0 else "—"
    total_str = format_usd(total) if usdc >= 0 else "~" + format_usd(total)
    _bl(f"   {'USDC.e':<16} {C.Y}{usdc_str}{C.X}")
    _bl(f"   {'Posiciones':<16} {C.Y}{format_usd(pos_val)}{C.X}  ({n_mkts} mercados)")
    _bl(f"   {'─' * (_BOX_W - 4)}")
    _bl(f"   {'Total':<16} {C.Y}{total_str}{C.X}")

    # ── RENDIMIENTO / ROI ───────────────────────────────────────────────────
    gain_est  = SESSION_STATS.get("total_gain_estimate", 0.0)
    cost_est  = SESSION_STATS.get("total_cost_estimate", 0.0)
    _sect("Rendimiento")
    # Esta sesión = diferencia real: (Total actual = USDC + posiciones) - balance al arranque
    if _session_start_bal > 0:
        _ses_pnl = total - _session_start_bal
        _ses_pct = 100.0 * _ses_pnl / _session_start_bal
        _sc  = C.G if _ses_pnl >= 0 else C.R
        _ss  = "+" if _ses_pnl >= 0 else ""
        _arr = "▲" if _ses_pnl >= 0 else "▼"
        _bl(f"   {_arr} {'Esta sesión':<14} {_sc}{format_usd(_ses_pnl, signed=True)}  ({_ss}{_ses_pct:.1f}%){C.X}"
            f"  inicio: {format_usd(_session_start_bal)}")
    if gain_est > 0 or cost_est > 0:
        gc   = C.G if gain_est >= 0 else C.R
        _bl(f"   {'Est. redeems':<16} {gc}{format_usd(gain_est, signed=True)}{C.X}")

    # ── ACTIVIDAD ───────────────────────────────────────────────────────────
    _sect("Actividad")
    o_ok      = SESSION_STATS["orders_placed"]
    o_err     = SESSION_STATS["orders_failed"]
    bails     = SESSION_STATS.get("bail_outs", 0)
    one_side  = SESSION_STATS.get("one_side_retry_failed", 0)
    r_ok      = SESSION_STATS.get("redemptions", 0)
    r_err     = SESSION_STATS.get("redeem_failed", 0)
    o_col     = C.G if o_err == 0 else C.Y
    r_col     = C.C if r_err == 0 else C.Y
    bail_col  = C.G if bails == 0 else (C.Y if bails < 3 else C.R)
    gain_s    = format_usd(gain_est, signed=True)
    gain_col  = C.G if gain_est > 0 else (C.X if gain_est == 0 else C.R)
    gain_lbl  = "Ganancia: " if gain_est >= 0 else "Pérdida:  "
    _bl(f"   Órdenes   {o_col}{o_ok:>3} ok  {o_err} err{C.X}   Bail-outs: {bail_col}{bails}{C.X}   One-side retry fail: {one_side}")
    _bl(f"   Redeems   {r_col}{r_ok:>3} ok  {r_err} err{C.X}   {gain_lbl}{gain_col}{gain_s}{C.X}")

    # ── FILL RATE ───────────────────────────────────────────────────────────
    n_entered  = SESSION_STATS.get("markets_entered", 0)
    n_both     = SESSION_STATS.get("pairs_both_filled", 0)
    n_one      = SESSION_STATS.get("pairs_one_filled", 0)
    n_resolved = n_both + n_one + bails
    fill_real  = min(1.0, n_both / n_resolved) if n_resolved > 0 else None
    fill_model = P_BOTH_FILL_MODEL
    if n_resolved > 0 or n_entered > 0:
        _sect("Fill Rate")
        # Resueltos = denominador del fill (both+single+bail); así el % se entiende de un vistazo
        _bl(f"   Resueltos: {n_resolved}   {C.G}✓ Ambos: {n_both}{C.X}   {C.Y}½ Single: {n_one}{C.X}   {C.R}✗ Bail: {bails}{C.X}")
        if fill_real is not None:
            fill_col = (C.G if fill_real >= fill_model * 0.85
                        else C.Y if fill_real >= fill_model * 0.60
                        else C.R)
            delta   = fill_real - fill_model
            delta_s = f"{'+' if delta >= 0 else ''}{delta:.1%}"
            _bl(f"   Fill real: {fill_col}{fill_real:.1%}{C.X}   Modelo: {fill_model:.0%}   Δ{delta_s}")
            # Sugerencia para adaptar .env según esta sesión (solo con muestra mínima)
            if n_resolved >= 5:
                _suggested = max(0.01, min(0.99, round(fill_real, 2)))
                _bl(f"   {C.Y}Para adaptar .env a esta sesión: PLACE_45_5M_P_BOTH_FILL_MODEL={_suggested:.2f}{C.X}")
        else:
            _bl(f"   Fill real: —   (sin mercados cerrados aún)")
        log.debug("[FILL_SUMMARY] entered=%d both=%d one=%d bail=%d fill_real=%s",
                  n_entered, n_both, n_one, bails,
                  f"{fill_real:.3f}" if fill_real is not None else "N/A")
        # Sanity: avisar si fill real se aleja mucho del modelo (cambio de régimen o bug)
        # Avisos solo con muestra suficiente (evitar ruido: 4 resueltos → 50% puede ser casual)
        if fill_real is not None and n_resolved >= 12:
            if fill_real < 0.60:
                log.warning(
                    "[FILL] Fill real %.0f%% muy por debajo del modelo %.0f%% — muchos single leg (solo UP o solo DN llenó). "
                    "Puede ser liquidez/timing; revisar horario o recalibrar P_BOTH_FILL_MODEL.",
                    fill_real * 100, fill_model * 100,
                )
                _alert(
                    f"⚠️ [5m] Fill real {fill_real:.0%} muy bajo (modelo {fill_model:.0%}). Muchas patas únicas; revisar o recalibrar.",
                    "warn", "place_45_5m",
                )
            elif fill_real > 0.95:
                log.warning(
                    "[FILL] Fill real %.0f%% muy por encima del modelo %.0f%% — considerar subir PLACE_45_5M_P_BOTH_FILL_MODEL.",
                    fill_real * 100, fill_model * 100,
                )
                _alert(
                    f"📈 [5m] Fill real {fill_real:.0%} muy alto (modelo {fill_model:.0%}). Valorar subir P_BOTH_FILL_MODEL.",
                    "info", "place_45_5m",
                )

    # ── POSICIONES ABIERTAS (shares = UP+DN por mercado, inversión, valor actual) ─
    if merged:
        _sect("Posiciones abiertas")
        _bl(f"   {C.B}{'Mercado':<14}  {'Sh(Σ)':>6}  {'Inversión':>10}  {'Valor':>10}{C.X}")
        _bl(f"   {'─' * 14}  {'─' * 6}  {'─' * 10}  {'─' * 10}")
        for m in merged[:8]:
            slot = _short_market_title(m["title"])
            inv = m["shares"] * PRICE
            _bl(f"   {C.Y}{slot:<14}{C.X}  {m['shares']:>6.0f}  {format_usd(inv):>10}  {format_usd(m['value']):>10}")

    # ── ERRORES NUEVOS (agrupados, sin spam) ────────────────────────────────
    all_errors  = SESSION_STATS.get("errors", [])
    new_errors  = all_errors[_last_summary_error_count:]
    _last_summary_error_count = len(all_errors)
    if new_errors:
        # Agrupar por mensaje (primeros 55 chars) y contar repeticiones
        _err_counts: dict[str, int] = {}
        for _e in new_errors:
            _key = ((_e.get("error") or _e.get("hint") or _e.get("side") or "?")[:55]).strip()
            _err_counts[_key] = _err_counts.get(_key, 0) + 1
        # Mostrar máx 3 tipos distintos en una línea cada uno
        _sect("Errores")
        for _msg, _cnt in list(_err_counts.items())[:3]:
            _cnt_s = f" {C.Y}(x{_cnt}){C.X}" if _cnt > 1 else ""
            _bl(f"  {C.R}⚠{C.X} {_msg}{_cnt_s}")

    # ── PIE ─────────────────────────────────────────────────────────────────
    _sect()
    _bl(f"   Ciclo #{loop_count}   ·   Next redeem: {next_redeem_s:.0f}s   ·   {ts_str}")
    log.info("%s└%s┘%s", C.B, "─" * _BOX_W, C.X)


async def run():
    global WALLET_ADDRESS, redeem_r_requested, BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN, USABLE_BUDGET, MIN_WALLET_RESERVE, _redeem_lock, _session_stopped
    _redeem_lock = asyncio.Lock()
    log.info("%sLog file: %s%s", C.B, LOG_FILE, C.X)
    log.info("%sInitializing SDK (BTC 5m markets)...%s", C.B, C.X)
    client = init_clob_client()
    relayer = init_relayer()

    wallet_address = ""
    usdc_bal = -1.0
    try:
        from eth_account import Account
        pk = os.environ.get("POLYMARKET_PRIVATE_KEY", "")
        if pk:
            wallet_address = Account.from_key(pk).address
            WALLET_ADDRESS = wallet_address
            usdc_bal = get_usdc_balance(wallet_address)
            if usdc_bal >= 0:
                log.info(" %sUSDC.e balance (MetaMask): $%.2f%s", C.Y, usdc_bal, C.X)
    except Exception:
        pass

    # Aplicar Kelly sizing si está habilitado y tenemos balance MetaMask
    if KELLY_ENABLED and usdc_bal > 0:
        BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN = apply_kelly_sizing(usdc_bal)
        USABLE_BUDGET = BUDGET_PER_MARKET * MAX_MARKETS_EXPOSURE
    elif KELLY_ENABLED:
        log.warning(" Kelly habilitado pero no se pudo leer balance MetaMask — usando config estática.")

    _cap_str = f" Cap $%.0f" % _MAX_BUDGET_ENV if _MAX_BUDGET_ENV > 0 else ""
    log.info("%sSDK ready [5m].%s Usable: $%.1f | Per market: $%.1f | UP: %d DN: %d @ %.2f%s",
             C.B, _cap_str, USABLE_BUDGET, BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN, PRICE, C.X)
    if relayer:
        log.info(" %sAuto-redeem %son%s (relayer gasless)\n", C.B, C.C, C.X)
    else:
        log.info(" %sAuto-redeem %soff%s (no builder creds)\n", C.B, C.Y, C.X)
    if HOURLY_ONCHAIN_SWEEP:
        log.info(" %sBarrido on-chain horario activo (:%02d UTC).%s", C.B, HOURLY_SWEEP_MINUTE, C.X)
    _start_redeem_r_listener()
    if sys.stdin.isatty():
        log.info(" %sConsola: pulsa **r** para Redeem all.%s\n", C.Y, C.X)
    if not (TELEGRAM_ALLOWED_CHAT_IDS or "").strip():
        log.info(" %sAlertas Telegram: no se enviarán (configura TELEGRAM_ALLOWED_CHAT_IDS y ejecuta telegram_bot.py).%s", C.Y, C.X)
    # Balance CLOB + AUTO MIN_WALLET_RESERVE basado en Kelly
    global _session_start_bal
    clob_bal: float = 0.0
    clob_bal, clob_allow = await get_collateral_balance_allowance(client)
    if clob_bal >= 0 and clob_allow >= 0:
        _session_start_bal = clob_bal
        _write_session_data(clob_bal)
        log.info("Balance for orders (CLOB): %s | Allowance: %s", format_usd(clob_bal), format_usd(clob_allow))
        if KELLY_ENABLED and clob_bal > 0:
            # Recalcular Kelly con el balance CLOB real (no MetaMask que puede ser $0
            # si todo el capital está depositado en el exchange).
            _update_kelly_from_balance(clob_bal)
            log.info(" Reservas desactivadas — CLOB íntegro disponible para compras.")
        if SESSION_STOP_LOSS_PCT > 0:
            log.info(" Stop-loss sesión  : %.0f%% — no nuevas entradas si balance cae tanto (solo redeems/bails)", SESSION_STOP_LOSS_PCT)
        recommended = BUDGET_PER_MARKET
        _auto_approve_enabled = _CONFIG_AUTO_APPROVE
        # Ejecutar auto-approve si falta USDC allowance O si falta CTF (necesario para SELL/bail-out)
        _need_approve = clob_allow == 0.0 or (wallet_address and not check_ctf_allowance(wallet_address))
        if _need_approve and _auto_approve_enabled:
            if clob_allow == 0.0:
                log.warning("%s[AUTO-APPROVE] Allowance=0, intentando auto-aprobación on-chain...%s", C.Y, C.X)
            else:
                log.warning("%s[AUTO-APPROVE] CTF no aprobado, intentando setApprovalForAll on-chain...%s", C.Y, C.X)
            try:
                from src.utils.auto_approve import ensure_allowances
                _pk = _get_private_key()
                _ok = await ensure_allowances(_pk, log)
                if _ok:
                    clob_bal, clob_allow = await get_collateral_balance_allowance(client, force=True)
                    _allow_disp = "∞ (max)" if clob_allow == 0.0 else f"${clob_allow:.2f}"
                    log.info("%s[AUTO-APPROVE] ✓ Allowances on-chain OK (%s) — listo para operar%s",
                             C.G, _allow_disp, C.X)
                    # Comprobar CTF de nuevo: si sigue sin aprobar, bail/SELL fallará
                    if wallet_address and not check_ctf_allowance(wallet_address):
                        log.error("%s[AUTO-APPROVE] CTF sigue sin aprobar tras ensure_allowances — ejecuta: python scripts/tools/approve_allowance.py%s", C.R, C.X)
                else:
                    log.error("%s[AUTO-APPROVE] ✗ Fallo — verifica POL gas y conexión Polygon%s", C.R, C.X)
            except Exception as _ae:
                log.error("%s[AUTO-APPROVE] Error: %s%s", C.R, _ae, C.X)
        elif clob_allow == 0.0:
            log.error(
                "%s⛔ ALLOWANCE = $0 — CLOB no puede gastar USDC.e. "
                "Activa AUTO_APPROVE o ejecuta:%s",
                C.R, C.X,
            )
            log.error("%s  → PLACE_45_5M_AUTO_APPROVE=true en .env  (o python scripts/tools/approve_allowance.py)%s", C.R, C.X)
        elif clob_bal < 5.0 or clob_allow < 5.0:
            log.warning(
                "Minimum to place orders: $5 balance + $5 allowance (recommended $%.0f+). Wallet may be insufficient.",
                recommended,
            )
        else:
            log.info("Minimum: $5 balance + $5 allowance (recommended $%.0f+ for this bot). Wallet OK.", recommended)
    # Verificar allowance CTF on-chain (necesario para SELL / bail-out). Debe estar OK desde el inicio.
    if wallet_address:
        _ctf_ok = check_ctf_allowance(wallet_address)
        if _ctf_ok:
            log.info("%sCTF allowance OK (sell/bail-out habilitado).%s", C.G, C.X)
        else:
            log.warning("%s⚠ CTF allowance NO configurado — bail-out/SELL fallarán con 'not enough allowance'.%s", C.Y, C.X)
            log.warning("%s  Solución: python scripts/tools/approve_allowance.py  (o PLACE_45_5M_AUTO_APPROVE=true y reiniciar)%s", C.Y, C.X)
            if _auto_approve_enabled:
                log.warning("%s  Si acabas de aprobar, reinicia el bot para que verifique de nuevo.%s", C.Y, C.X)
    ws_feed = WSBookFeed()
    btc_feed = WSBtcPriceFeed()
    placed_markets = set()
    past_markets = {}
    loop_count = 0
    _last_auto_approve_ts: list[float] = [0.0]  # cooldown re-aprobación durante sesión
    _btc_task: asyncio.Task | None = None

    _write_pid_file()
    global _http_client
    _http_client = httpx.AsyncClient(
        timeout=max(int(GAMMA_HTTP_TIMEOUT), int(DATA_API_HTTP_TIMEOUT or 5))
    )
    _btc_task = asyncio.create_task(btc_feed.start())

    async def _cleanup_feeds() -> None:
        """Cancelar tasks de WS y cliente HTTP compartido al salir del bot."""
        global _http_client
        if _http_client:
            try:
                await _http_client.aclose()
            except Exception:
                pass
            _http_client = None
        try:
            if _btc_task and not _btc_task.done():
                _btc_task.cancel()
                try:
                    await _btc_task
                except (asyncio.CancelledError, Exception):
                    pass
        except Exception:
            pass
        try:
            await ws_feed.close()
        except Exception:
            pass
        try:
            await btc_feed.stop()
        except Exception:
            pass

    # market_resolved callback: dispara redeem inmediato sin esperar el intervalo
    _redeem_now_flag: list[bool] = [False]

    def _on_market_resolved(condition_id: str, winning_asset_id: str) -> None:
        log.info(
            " [WS] market_resolved (5m): condition=%s winner=%s — redeem inmediato",
            condition_id[:16], winning_asset_id[:16] if winning_asset_id else "?",
        )
        for ts_key, info in past_markets.items():
            mkt_cid = info.get("condition_id", "")
            up_tok = info.get("up_token", "")
            dn_tok = info.get("dn_token", "")
            if (
                (mkt_cid and mkt_cid == condition_id)
                or winning_asset_id in (up_tok, dn_tok)
            ):
                if not info.get("closed"):
                    info["closed"] = True
                    log.info(" [WS] Mercado 5m ts=%d marcado como cerrado", ts_key)
        _redeem_now_flag[0] = True

    ws_feed.on_market_resolved = _on_market_resolved

    now = int(time.time())
    log.info("%sScanning recent 5m markets for redemption (window=%ds)...%s", C.B, PAST_MARKETS_WINDOW_SECONDS, C.X)
    # Recopilar todos los timestamps a escanear (ventana configurable: default 2h → 24 mercados → 48 tokens WS)
    _scan_ts_list: list[int] = []
    _s = REF_EPOCH
    while _s < now - PAST_MARKETS_WINDOW_SECONDS:
        _s += MARKET_INTERVAL
    while _s < now:
        _scan_ts_list.append(_s)
        _s += MARKET_INTERVAL
    # Lanzar todas las llamadas get_market_info EN PARALELO
    async def _safe_mkt(slug: str) -> dict | None:
        try:
            return await get_market_info(slug)
        except Exception:
            return None
    _scan_slugs   = [f"{SLUG_PREFIX}-{t}" for t in _scan_ts_list]
    _scan_results = await asyncio.gather(*[_safe_mkt(s) for s in _scan_slugs])
    for _scan_t, _scan_m in zip(_scan_ts_list, _scan_results):
        if _scan_m is not None:
            past_markets[_scan_t] = {
                "redeemed":    False,
                "up_token":    _scan_m["up_token"],
                "dn_token":    _scan_m["dn_token"],
                "title":       _scan_m.get("title", ""),
                "condition_id": _scan_m.get("conditionId", ""),
                "we_entered":  False,  # escaneo inicial: no sabemos si entramos; no clasificar FILL
            }
            placed_markets.add(_scan_t)
    log.info("%sFound %d 5m market(s) to track (redemption).%s\n", C.B, len(past_markets), C.X)

    last_ws_prices = {}
    _cycle_line_pos_cache: dict[str, dict] = {}  # cid -> { up_shares, dn_shares, value }; se actualiza cada 20 ciclos
    last_redeem_ts = 0.0
    last_hour_onchain_sweep: int | None = None  # UTC hour del último barrido on-chain horario
    last_approval_check_ts = 0  # última vez que se ejecutó approve_allowance (cada APPROVAL_CHECK_INTERVAL)
    clob_bal = -1.0  # balance CLOB; se actualiza cada 80 ciclos o al revisar órdenes
    try:
        _bal, _ = await get_collateral_balance_allowance(client, force=True)
        if _bal >= 0:
            clob_bal = _bal
    except Exception as _e:
        log.debug(" Balance CLOB inicial no disponible: %s", _e)
    try:
        _init_pos = await fetch_positions(wallet_address)
        _cycle_line_pos_cache.update(_build_cycle_line_position_cache(_init_pos, past_markets))
    except Exception as _e:
        log.debug(" Caché posiciones ciclo: %s", _e)
    # Inicio: todos los tokens de la ventana (por si falta algo por redeem de sesiones anteriores)
    _init_tokens = []
    for _pm_info in past_markets.values():
        if _pm_info.get("up_token"):
            _init_tokens.append(_pm_info["up_token"])
        if _pm_info.get("dn_token"):
            _init_tokens.append(_pm_info["dn_token"])
    if _init_tokens:
        await ws_feed.start(_init_tokens)
        log.info("%sWS: %d token(s) al inicio (ventana completa, por redeem pendiente).%s", C.B, len(_init_tokens), C.X)

    while True:
        if os.path.exists(PAUSE_FILE):
            log.info(" Pausado (Telegram). Reanudar desde Bots. Quitar: %s", PAUSE_FILE)
            await asyncio.sleep(10)
            continue

        _graceful_stop = os.path.exists(GRACEFUL_STOP_FILE)
        if _graceful_stop and loop_count % 20 == 0:
            log.info(" %s[PARADA SEGURA]%s No nuevas órdenes; solo redeems/bails. Quitar: %s", C.Y, C.X, GRACEFUL_STOP_FILE)

        now = int(time.time())

        # Aprobación automática USDC/CTF cada APPROVAL_CHECK_INTERVAL_SECONDS (ej. cada hora)
        if APPROVAL_CHECK_INTERVAL_SECONDS > 0 and (now - last_approval_check_ts) >= APPROVAL_CHECK_INTERVAL_SECONDS:
            last_approval_check_ts = now
            _approve_script = os.path.join(PROJECT_ROOT, "scripts", "tools", "approve_allowance.py")
            _env = {**os.environ, "AUTO_APPROVE": "1"}

            def _run_approve():
                try:
                    return subprocess.run(
                        [sys.executable, _approve_script],
                        cwd=PROJECT_ROOT,
                        env=_env,
                        capture_output=True,
                        text=True,
                        timeout=120,
                    )
                except Exception as e:
                    log.warning("[approve_allowance] error: %s", e)
                    return None

            try:
                _result = await asyncio.to_thread(_run_approve)
                if _result and _result.returncode == 0:
                    log.info(" %s[approve_allowance]%s OK (USDC/CTF). Próxima en %d s", C.G, C.X, APPROVAL_CHECK_INTERVAL_SECONDS)
                elif _result and _result.returncode != 0 and (_result.stderr or _result.stdout):
                    log.debug("[approve_allowance] salida: %s %s", (_result.stdout or "")[:200], (_result.stderr or "")[:200])
            except asyncio.TimeoutError:
                log.warning("[approve_allowance] timeout 120 s")

        # Limpiar diccionarios al inicio del ciclo con el `now` fresco.
        # No quitar de past_markets los que aún no están redeemed/bailed, para no perder
        # mercados que el relayer no pudo reclamar y sí podrían ir on-chain después.
        _cutoff_now = now - PAST_MARKETS_WINDOW_SECONDS
        _cutoff_keep_pending = now - 86400 * 2  # 2 días: límite para pendientes (evitar dict infinito)
        def _keep_past(ts: int, v: dict) -> bool:
            if ts > _cutoff_now:
                return True
            if v.get("redeemed") or v.get("bailed"):
                return False
            return ts > _cutoff_keep_pending
        past_markets = {ts: v for ts, v in past_markets.items() if _keep_past(ts, v)}
        placed_markets = {ts for ts in placed_markets if ts > _cutoff_now}
        last_ws_prices = {ts: v for ts, v in last_ws_prices.items() if ts > _cutoff_now}

        # WS: solo mercados con posición (bail + línea de ciclo). Redeem no necesita libro.
        # Cada 80 ciclos actualizar suscripciones por si cambió el cache de posiciones.
        if loop_count % 80 == 0:
            _active_tokens = _tokens_for_markets_with_position(past_markets, _cycle_line_pos_cache)
            ws_feed.cleanup_tokens(_active_tokens)
            if _active_tokens and ws_feed.is_connected:
                await ws_feed.subscribe(_active_tokens)

        # Refrescar caché de posiciones cada 5 ciclos (~15s) para que one-leg profit detecte pronto
        _has_open = any(not info.get("bailed") and not info.get("redeemed") for info in past_markets.values())
        if _has_open and loop_count % 5 == 0:
            try:
                _pos = await fetch_positions(wallet_address)
                _cycle_line_pos_cache.clear()
                _cycle_line_pos_cache.update(_build_cycle_line_position_cache(_pos, past_markets))
            except Exception as _e:
                log.debug("[position_cache] refresh: %s", _e)

        # Bail al inicio del ciclo (reacción rápida al despertar; no esperar a gamma/place)
        try:
            bail_done = await check_bail_out(client, ws_feed, past_markets, btc_feed=btc_feed, position_cache=_cycle_line_pos_cache)
            if bail_done:
                clob_bal, _ = await get_collateral_balance_allowance(client, force=True)
                if clob_bal >= 0:
                    _update_kelly_from_balance(clob_bal)
                    log.debug("[Kelly] Recalculado tras bail (inicio ciclo): budget=$%.2f", BUDGET_PER_MARKET)
        except Exception as _bail_err:
            log.warning("[check_bail_out] error: %s", _bail_err)
            _stat_error({"type": "check_bail_out", "error": str(_bail_err)[:150]})

        # Segundo chequeo bail N s después (vende más rápido; 0 = desactivado)
        _has_pending = any(not info.get("bailed") and not info.get("redeemed") for info in past_markets.values())
        _did_extra_bail_sleep = _has_pending and BAIL_CHECK_INTERVAL_SECONDS > 0
        if _did_extra_bail_sleep:
            await asyncio.sleep(BAIL_CHECK_INTERVAL_SECONDS)
            try:
                bail_done = await check_bail_out(client, ws_feed, past_markets, btc_feed=btc_feed, position_cache=_cycle_line_pos_cache)
                if bail_done:
                    clob_bal, _ = await get_collateral_balance_allowance(client, force=True)
                    if clob_bal >= 0:
                        _update_kelly_from_balance(clob_bal)
                        log.debug("[Kelly] Recalculado tras bail (2º check): budget=$%.2f", BUDGET_PER_MARKET)
            except Exception as _bail_err2:
                log.warning("[check_bail_out 2º] error: %s", _bail_err2)

        timestamps = next_market_timestamps(now)
        # _did_extra_bail_sleep usado al final para acortar sleep y mantener ciclo ~LOOP_INTERVAL
        # Parada segura: no abrir nuevos mercados; solo redeems/bails en el resto del ciclo
        _ts_to_scan = [] if _graceful_stop else timestamps
        # No entrar en el primer slot (mercado ya en curso); solo en el siguiente y posteriores
        _ts_for_entry = (_ts_to_scan[1:] if len(_ts_to_scan) > 1 and SKIP_FIRST_MARKET else _ts_to_scan)

        # No abrir el siguiente mercado si algún abierto está en 1/2 (solo una rama llena).
        # Permitido: 0/2 (órdenes vivas, aún sin fill), 2/2 (cuadrado), o bailed/redeemed.
        # Así evitamos acumular one-legs; entramos en orden y limpios (primer mercado evitado con SKIP_FIRST_MARKET).
        _block_new_entry = False
        for _info in past_markets.values():
            if _info.get("bailed") or _info.get("redeemed"):
                continue
            if not _info.get("we_entered"):
                continue
            cid = (_info.get("condition_id") or _info.get("conditionId") or "").strip()
            if not cid:
                continue
            ent = _cycle_line_pos_cache.get(_norm_cid(cid)) or _cycle_line_pos_cache.get(cid) or {}
            up_s = float(ent.get("up_shares") or 0)
            dn_s = float(ent.get("dn_shares") or 0)
            one_filled = (up_s >= 0.5 and dn_s < 0.5) or (dn_s >= 0.5 and up_s < 0.5)
            if one_filled:
                _block_new_entry = True
                log.debug("[ENTRY] Bloqueado: hay mercado en 1/2 (UP=%.1f DN=%.1f), esperar 2/2 o bail", up_s, dn_s)
                break
        if _block_new_entry:
            _ts_for_entry = []

        # Diagnóstico cada 15 ciclos (reservas desactivadas: CLOB = disponible)
        if loop_count % 15 == 1 and loop_count > 1:
            _clob_diag = -1.0
            try:
                _cb, _ = await get_collateral_balance_allowance(client)
                if _cb >= 0:
                    _clob_diag = _cb
            except Exception:
                pass
            log.info(
                " %s[5m diagnóstico]%s parada_segura=%s | mercados_a_escanear=%d | CLOB=$%.2f",
                C.B, C.X, _graceful_stop, len(_ts_for_entry), _clob_diag,
            )

        for ts in _ts_for_entry:
            if ts in placed_markets:
                continue

            slug = f"{SLUG_PREFIX}-{ts}"

            try:
                mkt = await get_market_info(slug)
            except Exception as e:
                _stat_error({"type": "get_market", "slug": slug[:30], "error": str(e)[:100]})
                log.info(" %s[NO COMPRA]%s Mercado %s no disponible (Gamma): %s", C.Y, C.X, slug, str(e)[:80])
                continue

            secs_until = ts - now

            # Pre-suscripción WS: para mercados que aún no abren, suscribir tokens
            # ahora para que el servidor envíe snapshots y el depth check pase sin
            # REST fallback cuando el mercado abra. Sólo WS, ningún check de API.
            if not ws_feed.is_connected:
                await ws_feed.start([mkt["up_token"], mkt["dn_token"]])
            else:
                await ws_feed.subscribe([mkt["up_token"], mkt["dn_token"]])
            if secs_until > ENTRY_WINDOW_SECONDS:
                # Throttle: no loguear cada ciclo (cada 3s) para no inflar logs
                _now_pre = time.monotonic()
                if _now_pre - _pre_subscribe_log_ts.get(slug, 0) >= 60.0:
                    _pre_subscribe_log_ts[slug] = _now_pre
                    log.debug(" Pre-subscribed WS for %s (opens in %ds, entrada cuando ≤%ds)", slug, secs_until, ENTRY_WINDOW_SECONDS)
                continue  # mercado futuro: solo WS, sin balance/order checks

            # Paralelizar balance UP+DN (ahorra ~300-500ms)
            up_bal, dn_bal = await asyncio.gather(
                check_token_balance(client, mkt["up_token"]),
                check_token_balance(client, mkt["dn_token"]),
            )
            if up_bal > 0 or dn_bal > 0:
                placed_markets.add(ts)
                past_markets[ts] = {
                    "redeemed": False, "up_token": mkt["up_token"], "dn_token": mkt["dn_token"],
                    "title": mkt.get("title", ""), "condition_id": mkt.get("conditionId", ""),
                    "up_bal": -1, "dn_bal": -1,
                    "we_entered": True,  # tenemos posición → clasificar FILL (PAR COMPLETO / SINGLE LEG)
                    "entered_at": time.time(),
                }
                log.debug(" Ya hay posición en %s (UP=%.1f DN=%.1f) — skipping", slug, up_bal, dn_bal)
                continue

            # Reintento 1 vez en fallo de red (get_orders/get_balance) para no saltar mercado por un Request exception puntual
            live_orders: list = []
            clob_bal = -1.0
            for _check_attempt in range(2):
                try:
                    live_orders = await _get_live_orders(client)
                    clob_bal, _ = await get_collateral_balance_allowance(client)
                    break
                except Exception as _e:
                    err_s = str(_e).lower()
                    if _check_attempt == 0 and ("request" in err_s or "timeout" in err_s or "connection" in err_s):
                        log.debug(" Checks órdenes/balance falló (intento 1): %s — reintento sin espera", type(_e).__name__)
                        continue
                    log.debug(" Error en checks de órdenes/balance: %s", _e)
                    if _check_attempt > 0:
                        _alert(f"⚠️ [5m] API órdenes/balance falló tras reintento — {type(_e).__name__}: {str(_e)[:80]}", "warn", "place_45_5m")
                    break
            try:
                market_tokens = {mkt["up_token"], mkt["dn_token"]}
                existing = [o for o in live_orders
                            if o.get("status") == "LIVE"
                            and o.get("asset_id") in market_tokens]
                if existing:
                    placed_markets.add(ts)
                    past_markets[ts] = {
                        "redeemed": False, "up_token": mkt["up_token"], "dn_token": mkt["dn_token"],
                        "title": mkt.get("title", ""), "condition_id": mkt.get("conditionId", ""),
                        "up_bal": -1, "dn_bal": -1,
                        "we_entered": True,
                        "entered_at": time.time(),
                    }
                    log.debug(" Órdenes vivas en %s (%d) — skipping", slug, len(existing))
                    continue
                if _session_stopped:
                    log.debug(" Stop-loss sesión activo — no nuevas entradas (%s)", slug)
                    continue
                live_asset_ids = {o["asset_id"] for o in live_orders
                                 if o.get("status") == "LIVE" and o.get("asset_id")}
                markets_with_orders = len(live_asset_ids) // 2
                if markets_with_orders >= MAX_MARKETS_EXPOSURE:
                    log.info(" %s[NO COMPRA]%s Límite exposición (%d/%d mercados) — esperando", C.Y, C.X, markets_with_orders, MAX_MARKETS_EXPOSURE)
                    continue
                if clob_bal >= 0:
                    _update_kelly_from_balance(clob_bal)
            except Exception as _e:
                log.debug(" Error en checks de órdenes/balance: %s", _e)

            # --- A partir de aquí sí imprimimos la cabecera del mercado ---
            log.info("%s%s%s", C.B, "=" * 55, C.X)
            log.info("%s MARKET [5m]: %s%s", C.B, mkt.get("title", slug)[:50], C.X)
            log.info("%s Slug: %s | Starts in: %ds%s", C.B, slug, max(0, secs_until), C.X)

            # --- Filtro volatilidad CEX: no entrar si BTC se movió >X% en la ventana (tipo fast loop) ---
            if VOLATILITY_FILTER_PCT > 0 and btc_feed is not None:
                _vol_pct = btc_feed.pct_move_over_last_seconds(
                    seconds=float(VOLATILITY_WINDOW_SECONDS),
                    min_history_s=min(45.0, VOLATILITY_WINDOW_SECONDS * 0.4),
                )
                if _vol_pct is not None and abs(_vol_pct) >= VOLATILITY_FILTER_PCT:
                    log.info(
                        " %s[SKIP VOL]%s BTC movió %+.2f%% en los últimos %ds (umbral %.2f%%) — siguiente mercado.",
                        C.Y, C.X, _vol_pct, VOLATILITY_WINDOW_SECONDS, VOLATILITY_FILTER_PCT,
                    )
                    continue

            # --- Depth check: liquidez asimétrica → riesgo ejecución no-atómica ---
            up_depth = _ask_depth_at(ws_feed, mkt["up_token"], PRICE)
            dn_depth = _ask_depth_at(ws_feed, mkt["dn_token"], PRICE)
            _one_sided_thr = max(SHARES_UP, SHARES_DOWN) * 0.3
            if up_depth >= 0 and dn_depth >= 0:
                log.info(" Book depth @≤%.2f: UP=%.1f DN=%.1f shares (need %d)",
                         PRICE, up_depth, dn_depth, SHARES_UP)
                if (up_depth >= _one_sided_thr and dn_depth < 1.0) or \
                   (dn_depth >= _one_sided_thr and up_depth < 1.0):
                    log.warning(" %sDepth asimétrica (WS) — un lado sin liquidez. Saltando.%s",
                                C.Y, C.X)
                    continue
            else:
                # REST fallback: WS sin datos → consultar book via API para detectar asimetría.
                # Previene one-sided fills en mercados con liquidez desequilibrada.
                try:
                    _up_bk, _dn_bk = await asyncio.gather(
                        asyncio.to_thread(client.get_order_book, mkt["up_token"]),
                        asyncio.to_thread(client.get_order_book, mkt["dn_token"]),
                    )
                    def _rest_depth_at(book_r, max_p: float) -> float:
                        try:
                            asks = getattr(book_r, "asks", None) or []
                            return sum(
                                float(getattr(a, "size", 0) or 0)
                                for a in asks
                                if float(getattr(a, "price", 99) or 99) <= max_p
                            )
                        except Exception:
                            return 0.0
                    up_depth_r = _rest_depth_at(_up_bk, PRICE)
                    dn_depth_r = _rest_depth_at(_dn_bk, PRICE)
                    log.debug(" REST depth @≤%.2f: UP=%.1f DN=%.1f shares (WS fallback)",
                              PRICE, up_depth_r, dn_depth_r)
                    if (up_depth_r >= _one_sided_thr and dn_depth_r < 1.0) or \
                       (dn_depth_r >= _one_sided_thr and up_depth_r < 1.0):
                        log.warning(" %sDepth asimétrica (REST) — un lado sin liquidez. Saltando.%s",
                                    C.Y, C.X)
                        continue
                except Exception as _de:
                    log.warning(" REST depth fallback falló: %s — entrando sin check", _de)

            # --- Pre-fetch fee para ambas patas en paralelo (evita fallo/timeout en una sola pata) ---
            fee_up, fee_dn = await asyncio.gather(
                asyncio.to_thread(get_fee_rate_bps, mkt["up_token"], client),
                asyncio.to_thread(get_fee_rate_bps, mkt["dn_token"], client),
            )
            # Log explícito: siempre apostamos el mismo número de shares a cada lado (50/50). Ver docs/5M_FAST_LOOP_ASIMETRIA_PEAK_ROI.md
            _cost_est = (SHARES_UP + SHARES_DOWN) * ORDER_PRICE
            log.info(" Placing: UP %d + DOWN %d @ %s (cost ~%s)",
                     SHARES_UP, SHARES_DOWN, format_usd(ORDER_PRICE), format_usd(_cost_est))
            # --- Colocar UP y DOWN: secuencial con delay si ORDER_SIDES_DELAY > 0 (reduce single-leg / spam API) ---
            _place_t0 = time.time()
            if ORDER_SIDES_DELAY_SECONDS > 0:
                up_id, up_err = await place_order(client, mkt["up_token"], "UP ", SHARES_UP, ORDER_PRICE, fee_bps=fee_up)
                await asyncio.sleep(ORDER_SIDES_DELAY_SECONDS)
                dn_id, dn_err = await place_order(client, mkt["dn_token"], "DOWN", SHARES_DOWN, ORDER_PRICE, fee_bps=fee_dn)
            else:
                (_up_id, _up_err), (_dn_id, _dn_err) = await asyncio.gather(
                    place_order(client, mkt["up_token"], "UP ", SHARES_UP, ORDER_PRICE, fee_bps=fee_up),
                    place_order(client, mkt["dn_token"], "DOWN", SHARES_DOWN, ORDER_PRICE, fee_bps=fee_dn),
                )
                up_id, up_err, dn_id, dn_err = _up_id, _up_err, _dn_id, _dn_err

            placed = (1 if up_id else 0) + (1 if dn_id else 0)
            _place_elapsed = time.time() - _place_t0
            log.info(" %sDone: %d order(s) placed (%s) en %.1fs. Max cost this market: $%.2f%s",
                     C.G, placed, "secuencial" if ORDER_SIDES_DELAY_SECONDS > 0 else "paralelo", _place_elapsed, BUDGET_PER_MARKET, C.X)

            # Si solo se colocó una orden (fallo API): retry de la pata fallida; si sigue fallando, cancelar la única para no dejar one-sided.
            if placed == 1:
                failed_token = mkt["dn_token"] if up_id else mkt["up_token"]
                failed_label = "DOWN" if up_id else "UP "
                failed_shares = SHARES_DOWN if up_id else SHARES_UP
                success_token = mkt["up_token"] if up_id else mkt["dn_token"]
                # Motivo por el que no entró la 2ª apuesta (429, timeout, fee, etc.)
                second_leg_error = (dn_err if up_id else up_err) or "?"
                log.warning(
                    " %s[ONE-SIDE]%s Solo 1 orden colocada — 2ª pata (%s) falló: %s. Reintentando en 0.35s…",
                    C.Y, C.X, failed_label.strip(), second_leg_error[:80],
                )
                await asyncio.sleep(0.35)  # breve pausa antes de retry
                failed_fee_bps = await asyncio.to_thread(get_fee_rate_bps, failed_token, client)
                retry_id, retry_err = await place_order(client, failed_token, failed_label, failed_shares, ORDER_PRICE, fee_bps=failed_fee_bps)
                if retry_id:
                    placed = 2
                    log.info(" %s[ONE-SIDE] Retry OK — segunda orden colocada.%s", C.G, C.X)
                else:
                    await cancel_market_orders(client, {success_token})
                    SESSION_STATS["one_side_retry_failed"] += 1
                    _n = SESSION_STATS["one_side_retry_failed"]
                    log.warning(
                        " %s[ONE-SIDE] Retry fallido — orden única cancelada (motivo retry: %s). Próximo ciclo reintenta.%s",
                        C.Y, (retry_err or "?")[:60], C.X,
                    )
                    if _n == 3:
                        _alert(
                            f"⚠️ [5m] One-sided retry fallido 3+ veces esta sesión — API/red inestable. Revisar logs del bot.",
                            "warn",
                            "place_45_5m",
                        )
                    _live_orders_cache_ts = 0.0
                    _token_bal_cache.pop(mkt["up_token"], None)
                    _token_bal_cache.pop(mkt["dn_token"], None)
                    continue
            elif placed == 0:
                log.warning(" Ambas órdenes fallaron (UP: %s | DOWN: %s) — siguiente ciclo reintenta.",
                            (up_err or "?")[:40], (dn_err or "?")[:40])
                continue

            if placed > 0:
                SESSION_STATS["markets_entered"] += 1

            placed_markets.add(ts)
            _btc_open = btc_feed.best_price()
            past_markets[ts] = {
                "redeemed": False, "up_token": mkt["up_token"], "dn_token": mkt["dn_token"],
                "title": mkt.get("title", ""), "condition_id": mkt.get("conditionId", ""),
                "btc_open_price": _btc_open,
                "up_bal": -1, "dn_bal": -1,
                "we_entered": True,
                "entered_at": time.time(),
            }
            # Invalidar cachés: balance de tokens y lista de órdenes cambian tras colocar
            _live_orders_cache_ts = 0.0
            _token_bal_cache.pop(mkt["up_token"], None)
            _token_bal_cache.pop(mkt["dn_token"], None)
            if _btc_open:
                log.info(" [BTC-FEED] Precio apertura BTC: $%.2f (umbral bail: %.1f%%)",
                         _btc_open, BAIL_BTC_PCT)

        try:
            bail_done = await check_bail_out(client, ws_feed, past_markets, btc_feed=btc_feed, position_cache=_cycle_line_pos_cache)
            if bail_done:
                clob_bal, _ = await get_collateral_balance_allowance(client, force=True)
                if clob_bal >= 0:
                    _update_kelly_from_balance(clob_bal)
                    log.debug("[Kelly] Recalculado tras bail: budget=$%.2f reserve=$%.2f", BUDGET_PER_MARKET, MIN_WALLET_RESERVE)
        except Exception as _bail_err:
            log.warning("[check_bail_out] error: %s", _bail_err)
            _stat_error({"type": "check_bail_out", "error": str(_bail_err)[:150]})

        now_f = time.time()
        _redeems_before = SESSION_STATS.get("redemptions", 0)
        if redeem_r_requested:
            redeem_r_requested = False
            log.info(" %sRedeem all (tecla r)...%s", C.Y, C.X)
            await try_redeem_all(client, relayer, past_markets)
            last_redeem_ts = now_f
        elif _redeem_now_flag[0]:
            _redeem_now_flag[0] = False
            log.info(" %sRedeem inmediato (market_resolved via WS)...%s", C.Y, C.X)
            await try_redeem_all(client, relayer, past_markets)
            last_redeem_ts = now_f
        elif not REDEEM_INTERVAL or (now_f - last_redeem_ts) >= REDEEM_INTERVAL:
            await try_redeem_all(client, relayer, past_markets)
            last_redeem_ts = now_f
        # Si hubo redeems exitosos, refrescar balance y recalcular Kelly inmediatamente
        # para que el siguiente mercado use el presupuesto actualizado.
        if SESSION_STATS.get("redemptions", 0) > _redeems_before:
            clob_bal, _ = await get_collateral_balance_allowance(client, force=True)
            if clob_bal >= 0:
                _update_kelly_from_balance(clob_bal)

        # Barrido on-chain cada hora (Data API redeemable → on-chain; evita dejar dinero colgado)
        if HOURLY_ONCHAIN_SWEEP and (WALLET_ADDRESS or "").strip():
            _utc = datetime.now(timezone.utc)
            _hour, _min = _utc.hour, _utc.minute
            if _min == HOURLY_SWEEP_MINUTE and _hour != last_hour_onchain_sweep:
                last_hour_onchain_sweep = _hour
                if _redeem_lock is not None:
                    await _redeem_lock.acquire()
                try:
                    log.info(" %s[REDEEM]%s Barrido on-chain horario (:%02d)...", C.C, C.X, HOURLY_SWEEP_MINUTE)
                    _n = await _run_onchain_sweep_only(client, (WALLET_ADDRESS or "").strip(), past_markets)
                    if _n > 0:
                        log.info(" %s[Redeemed %d market(s) barrido horario]%s", C.C, _n, C.X)
                        clob_bal, _ = await get_collateral_balance_allowance(client, force=True)
                        if clob_bal >= 0:
                            _update_kelly_from_balance(clob_bal)
                finally:
                    if _redeem_lock is not None and _redeem_lock.locked():
                        _redeem_lock.release()

        # Parada segura: cuando todos los mercados están redeemed o bailed, notificar y salir
        if _graceful_stop and past_markets:
            _pending = [ts for ts, info in past_markets.items() if not info.get("redeemed") and not info.get("bailed")]
            if not _pending:
                try:
                    if os.path.exists(GRACEFUL_STOP_FILE):
                        os.remove(GRACEFUL_STOP_FILE)
                except Exception:
                    pass
                _alert(
                    "✅ [5m] Parada segura completada — todos los mercados cerrados (redeems/bails). Dinero recuperado. Bot detenido.",
                    "info",
                    "place_45_5m",
                )
                log.info(" %s[PARADA SEGURA]%s Todos los mercados cerrados. Notificación enviada. Saliendo.", C.G, C.X)
                break
        elif _graceful_stop and not past_markets:
            try:
                if os.path.exists(GRACEFUL_STOP_FILE):
                    os.remove(GRACEFUL_STOP_FILE)
            except Exception:
                pass
            _alert(
                "✅ [5m] Parada segura completada — no había posiciones abiertas. Bot detenido.",
                "info",
                "place_45_5m",
            )
            log.info(" %s[PARADA SEGURA]%s Sin posiciones. Notificación enviada. Saliendo.", C.G, C.X)
            break

        for ts, info in past_markets.items():
            if info.get("bailed") or info.get("redeemed"):
                continue
            up_ask = ws_feed.get_best_ask(info.get("up_token", ""))
            dn_ask = ws_feed.get_best_ask(info.get("dn_token", ""))
            if up_ask is not None or dn_ask is not None:
                last_ws_prices[ts] = (up_ask, dn_ask)

        loop_count += 1
        # Línea: mercados por color; ask solo en el mercado activo (ventana 5m actual)
        # En mercados resueltos: ganador≈1.00, perdedor≈0.01 → no “equilibrado” es normal
        _cb = clob_bal if clob_bal >= 0 else 0.0  # type: ignore[name-defined]
        _write_session_data(_cb)
        _now = time.time()
        _market_colors = (C.Y, C.C, C.M, C.G, C.B)  # rotar por mercado
        parts: list[str] = []
        _open_ts = sorted([t for t, inf in past_markets.items() if not inf.get("bailed") and not inf.get("redeemed")])
        for _idx, _ts_k in enumerate(_open_ts):
            _mkt_col = _market_colors[_idx % len(_market_colors)]
            _raw_title = past_markets.get(_ts_k, {}).get("title", "")
            _lbl = _short_market_title(_raw_title) if _raw_title else (
                lambda _dt: f"{_dt.hour%12 or 12}:{_dt.minute:02d}{'PM' if _dt.hour>=12 else 'AM'}"
            )(datetime.fromtimestamp(_ts_k))
            _cid = past_markets.get(_ts_k, {}).get("condition_id", "")
            _pos = _cycle_line_pos_cache.get(_cid, {}) if _cid else {}
            _us = _pos.get("up_shares", 0) or 0
            _ds = _pos.get("dn_shares", 0) or 0
            _sh = _us + _ds
            _val = _pos.get("value", 0) or 0
            _inv = _sh * PRICE  # lo invertido (coste)
            _win = _val >= _inv
            _arr = "▲" if _win else "▼"
            _arr_col = C.G if _win else C.R
            # Ask solo en el mercado activo (ventana 5m: ts <= now < ts+300)
            _is_active = _ts_k <= _now < _ts_k + 300
            _ask_str = ""
            if _is_active:
                _up_p, _dn_p = last_ws_prices.get(_ts_k, (None, None))
                if _up_p is not None or _dn_p is not None:
                    _ask_str = f"  ask ↑{_up_p:.2f}" if _up_p is not None else "  ask ↑—"
                    _ask_str += f" ↓{_dn_p:.2f}" if _dn_p is not None else " ↓—"
            _part = f"{_mkt_col}{_lbl}{C.X}  {C.B}|{C.X}  ↳ UP {_us:.0f} DN {_ds:.0f} Sh(Σ)={_sh:.0f}{_ask_str}  {C.B}|{C.X}  ({format_usd(_inv)}) {_arr_col}{_arr}{C.X} {format_usd(_val)}"
            parts.append(_part)
        # Balance sesión: Total = CLOB + posiciones (como en Session Summary). G/P = ganancia/pérdida real.
        _pos_val_sum = sum(m.get("value", 0) or 0 for m in _cycle_line_pos_cache.values())
        _total_now = _cb + _pos_val_sum
        if _session_start_bal > 0:
            _gp = _total_now - _session_start_bal
            _ses_pct  = 100.0 * _gp / _session_start_bal
            _ses_col  = C.G if _gp >= 0 else C.R
            _gp_sign = "+" if _gp >= 0 else "-"
            _gp_col = C.G if _gp >= 0 else C.R
            _roi_str  = (
                f"  {C.B}|{C.X}  {C.Y}CLOB {format_usd(_cb)}{C.X}  Pos {format_usd(_pos_val_sum)}{C.X}"
                f"  {_ses_col}{'▲' if _gp >= 0 else '▼'}"
                f"{'+' if _gp >= 0 else ''}{_ses_pct:.1f}%{C.X}"
                f"  ({_gp_col}G/P: {_gp_sign}{format_usd(abs(_gp))}{C.X})"
            )
        else:
            _roi_str = f"  {C.B}|{C.X}  {C.Y}CLOB {format_usd(_cb)}{C.X}  Pos {format_usd(_pos_val_sum)}{C.X}"
        # Una línea por mercado; luego línea de CLOB/Pos
        log.info("%s#%d [5m]%s%s", C.B, loop_count, C.X, _roi_str)
        if parts:
            for _p in parts:
                log.info("   %s", _p)
        else:
            log.info("   %s", f"{C.B}(sin posiciones aún){C.X}" if not past_markets else f"{C.B}(sin mercados abiertos){C.X}")

        # SESSION SUMMARY cada 20 ciclos (~60 s con LOOP_INTERVAL=3) — menos caja grande
        if loop_count % 20 == 0 and loop_count > 0:
            # fetch_positions y get_collateral en paralelo (ahorra ~300ms por summary)
            positions, (clob_now, clob_allow_now) = await asyncio.gather(
                fetch_positions(wallet_address),
                get_collateral_balance_allowance(client, force=True),
            )
            _cycle_line_pos_cache.clear()
            _cycle_line_pos_cache.update(_build_cycle_line_position_cache(positions, past_markets))
            # Re-aprobación automática si allowance se agotó durante la sesión (cooldown 5 min)
            if (
                0 < clob_allow_now < 5.0
                and _CONFIG_AUTO_APPROVE
                and (time.time() - _last_auto_approve_ts[0]) > 300
            ):
                try:
                    from src.utils.auto_approve import ensure_allowances
                    _pk = _get_private_key()
                    _ok = await ensure_allowances(_pk, log)
                    if _ok:
                        _last_auto_approve_ts[0] = time.time()
                        log.info("%s[AUTO-APPROVE] Re-aprobado durante sesión (allowance < $5).%s", C.G, C.X)
                        clob_now, clob_allow_now = await get_collateral_balance_allowance(client, force=True)
                except Exception as _ax:
                    log.warning("[AUTO-APPROVE] Re-aprobación en sesión falló: %s", _ax)
            _next_redeem = max(0, (REDEEM_INTERVAL or 0) - (time.time() - last_redeem_ts))
            _log_session_summary(wallet_address, positions, loop_count, _next_redeem)
            if clob_now >= 0:
                clob_bal = clob_now  # type: ignore[assignment]
                _update_kelly_from_balance(clob_bal)
                log.debug("[Kelly] Recalculado: budget=$%.2f UP=%d DN=%d reserve=$%.2f",
                          BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN, MIN_WALLET_RESERVE)
                if SESSION_STOP_LOSS_PCT > 0 and _session_start_bal > 0:
                    _sl_pct = (clob_bal - _session_start_bal) / _session_start_bal * 100
                    if _sl_pct <= -SESSION_STOP_LOSS_PCT:
                        _session_stopped = True
                        log.warning(
                            "%s[STOP-LOSS SESIÓN]%s Balance CLOB cayó %.1f%% desde inicio "
                            "($%.2f → $%.2f, umbral %.0f%%) — dejando de abrir nuevas posiciones.",
                            C.R, C.X, abs(_sl_pct), _session_start_bal, clob_bal, SESSION_STOP_LOSS_PCT,  # umbral en % positivo
                        )
                        _alert(
                            f"🛑 [5m] STOP-LOSS SESIÓN: balance cayó {abs(_sl_pct):.1f}% "
                            f"(${_session_start_bal:.2f}→${clob_bal:.2f}). No más entradas; solo redeems/bails.",
                            "error", "place_45_5m",
                        )

        # Mantener duración total del ciclo ~LOOP_INTERVAL (si hicimos sleep extra por bail, acortar aquí)
        _cycle_sleep = LOOP_INTERVAL_SECONDS - (BAIL_CHECK_INTERVAL_SECONDS if _did_extra_bail_sleep else 0.0)
        await asyncio.sleep(max(0.25, _cycle_sleep))

    await _cleanup_feeds()


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        log.info("\n%sStopped by user.%s", C.Y, C.X)
        _log_session_summary(WALLET_ADDRESS)
    finally:
        _remove_pid_file()
