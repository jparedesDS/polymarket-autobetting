"""
Bot BTC 15m: órdenes a 45c en UP y DOWN.
Config sostenible (reserva + límite exposición). Auto-redeem vía relayer gasless.

Uso: python scripts/place_45.py
"""

import asyncio
import atexit
import json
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
from src.utils.alerts import push_alert as _alert
from src.bot.dashboard import DashboardLogHandler, make_dashboard
from src.bot.ws_book_feed import WSBookFeed
from src.bot.ws_btc_price_feed import WSBtcPriceFeed
from src.polygon_rpc import get_polygon_w3

from dotenv import load_dotenv
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

# --- Logging setup ---
LOG_DIR = Path(PROJECT_ROOT) / "logs"
LOG_DIR.mkdir(exist_ok=True)
LOG_FILE = LOG_DIR / f"bot_{datetime.now().strftime('%Y%m%d')}.log"

log = logging.getLogger("place45")
log.setLevel(logging.DEBUG)
log.handlers.clear()

# Consola: INFO con formato bonito
ch = logging.StreamHandler()
ch.setLevel(logging.INFO)
ch.setFormatter(logging.Formatter(f"{C.B}%(asctime)s{C.X} %(message)s", datefmt="%H:%M:%S"))
log.addHandler(ch)

# Archivo: DEBUG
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

# Wallet (para resumen USDC.e al salir)
WALLET_ADDRESS = ""

# Tecla 'r' en consola: Redeem all bajo demanda
redeem_r_requested = False

# --- Dashboard Rich (desactivado por defecto; activar con PLACE_45_DASHBOARD=true en .env)
# Requiere Windows Terminal o terminal con soporte ANSI completo. En PowerShell estándar usar false.
DASHBOARD_ENABLED = os.getenv("PLACE_45_DASHBOARD", "false").strip().lower() in ("true", "1", "yes")
_dashboard = make_dashboard("place_45", "BTC 15m Arbitrage", max_markets=3)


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

# Session stats (ganancias, errores, etc.)
SESSION_STATS = {
    "start": datetime.now().isoformat(),
    "orders_placed": 0,
    "orders_failed": 0,
    # Fill tracking — base para calcular p_both_fill real vs modelo
    "markets_entered": 0,       # mercados donde pusimos ≥1 orden
    "pairs_both_filled": 0,     # UP+DN ambos presentes en el redeem → par completo (+11%)
    "pairs_one_filled": 0,      # solo una leg presente en el redeem (la otra nunca llenó)
    "bail_outs": 0,             # bail-out activado (single-leg, precio adverso)
    "redemptions": 0,
    "redeem_failed": 0,
    "total_cost_estimate": 0.0,
    "total_gain_estimate": 0.0,
    "errors": [],
}

# --- Config (economía $50, shares por % presupuesto) ---
TOTAL_BUDGET = 80  # Presupuesto total ($) — techo absoluto de gasto
RESERVE_PCT = 0.20  # 20% reserva
MAX_MARKETS_EXPOSURE = 2  # Máx. mercados con órdenes vivas
PCT_UP = 0.50
PCT_DOWN = 0.50
PRICE = 0.45

USABLE_BUDGET = TOTAL_BUDGET * (1 - RESERVE_PCT)
BUDGET_PER_MARKET = 80  # Puede ser sobreescrito por Kelly si KELLY_ENABLED=true
SHARES_UP = max(1, int((BUDGET_PER_MARKET * PCT_UP) / PRICE))
SHARES_DOWN = max(1, int((BUDGET_PER_MARKET * PCT_DOWN) / PRICE))

# --- Kelly Criterion (tamaño de posición basado en bankroll MetaMask) ---
# Calibrado con backtest Monte Carlo 10k paths, 408 mercados BTC 15m (60 días):
#
#   Fill rate real: 89.6%  |  E[ROI]/trade: +13.6%  |  Ventaja maker: +1.7%/trade
#
#   Kelly P95-drawdown < 20% (tabla MC real):
#     fill   Kelly safe   E[ROI]
#     55%    9%           +22% (escenario pesimista)
#     82%   16%           +15% (escenario realista)    ← zona conservadora
#     90%   22%           +13% (fill real)             ← máximo seguro con datos reales
#
#   DEFAULT = 0.15 → escenario conservador (P95 DD ~14%), subir a 0.18-0.22 si el fill
#   se mantiene >85% en las próximas 2 semanas. NO subir directamente a 0.22 sin
#   observar 1-2 semanas de P95 real en vivo (el MC asume bootstrap sin autocorrelación).
#
# KELLY_FRACTION = fracción del bankroll (MetaMask USDC.e) por mercado.
# Con 2 mercados máx → exposición total = 2 × KELLY_FRACTION × bankroll.
KELLY_ENABLED  = os.getenv("PLACE_45_KELLY_ENABLED",  "true").strip().lower() in ("true", "1", "yes")
KELLY_FRACTION = max(0.01, min(0.50, float(os.getenv("PLACE_45_KELLY_FRACTION", "0.15"))))
BAIL_PRICE = max(0.51, min(0.95, float(os.getenv("PLACE_45_BAIL_PRICE", "0.68") or 0.68)))
# BAIL_PRICE = 0.68 (era 0.72) — razonamiento Kelly + Monte Carlo:
#
#  Cuando el ask ganador llega a 0.68, el bid perdedor está ~0.30-0.32.
#  Esperar a 0.72 deja el bid perdedor en ~0.26-0.28 → pérdida adicional de
#  ~$0.04-0.06/share en la pierna perdedora. Con Kelly logarítmico la función
#  de utilidad penaliza más las pérdidas grandes que premia las ganancias
#  equivalentes, así que salir antes (0.68) maximiza el crecimiento geométrico
#  del bankroll. En simulaciones Monte Carlo sobre la distribución histórica de
#  movimientos BTC 15m, reducir BAIL_PRICE de 0.72→0.68 disminuye el CVaR-5%
#  sin impactar significativamente el valor esperado (los falsos positivos a
#  0.68 son escasos porque los mercados BTC raramente revierten desde 0.68).
#  (.env: PLACE_45_BAIL_PRICE)

# BAIL_BTC_PCT: umbral (%) de movimiento BTC para bail adelantado vía RTDS.
# Calibrado con dataset histórico 60d (408 mercados BTC 15m):
#   0.30% → precision 94.7% (131 triggers, 7 false+)  ← DEFAULT ÓPTIMO
#   0.35% → precision 94.2% (104 triggers, 6 false+)
#   0.50% → precision 88.0% ( 50 triggers, 6 false+)
# A 0.30% se activa 2.6x más veces con mejor precisión → más rescates.
# (.env: PLACE_45_BAIL_BTC_PCT)
BAIL_BTC_PCT = float(os.getenv("PLACE_45_BAIL_BTC_PCT", "0.3") or 0.3)
# P_BOTH_FILL_MODEL: fill rate histórico (dataset MC real). Solo se usa en display y stop-loss.
P_BOTH_FILL_MODEL = max(0.01, min(0.99, float(os.getenv("PLACE_45_P_BOTH_FILL_MODEL", "0.897") or 0.897)))
# Stop-loss de sesión: si el balance CLOB cae X% respecto al inicio → alerta + pausa opcional.
# 0 = desactivado. Ejemplo: -15 = pausa si balance cae >15% respecto al inicio.
SESSION_STOP_LOSS_PCT = float(os.getenv("PLACE_45_SESSION_STOP_LOSS_PCT", "0") or 0)
_session_start_bal: float = 0.0  # inicializado en run()
GAMMA_URL = "https://gamma-api.polymarket.com"
DATA_API = "https://data-api.polymarket.com"
POSITIONS_URL = f"{DATA_API}/positions"
DATA_API_HTTP_TIMEOUT = 5.0
REF_15M = 1771268400  # known 15m epoch anchor
CTF_ADDRESS = "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045"
USDC_ADDRESS = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
# Máx. redeems por pasada (1 redeem = 1 tx). Con 100 tx/día: ej. 5. 0 = sin límite
MAX_REDEEMS_PER_RUN = max(0, int(os.getenv("PLACE_45_MAX_REDEEMS_PER_RUN", "0") or 0))
# Segundos entre pasadas de redeem (mercados 15m: 60–120 s basta; 0 = cada ciclo ~5 s)
REDEEM_INTERVAL = max(0, int(os.getenv("PLACE_45_REDEEM_INTERVAL_SECONDS", "60") or 0))
# Delay entre cada redeem en la misma pasada (evitar 429: relayer 25/min). 0 = desactivado. Recomendado 3.
RELAYER_DELAY_BETWEEN_REDEEMS = max(0.0, float(os.getenv("RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS", "0") or 0))
# Segundos entre ciclos (WS prices, órdenes). Máx. velocidad: 0.25. No cambia la velocidad de las llamadas WS.
LOOP_INTERVAL_SECONDS = max(0.25, float(os.getenv("PLACE_45_LOOP_INTERVAL_SECONDS", "0.25") or 0.25))
# Resumen cada N ciclos (más lento para no tapar la visualización de WS prices).
SESSION_SUMMARY_EVERY_N_CYCLES = max(1, int(os.getenv("PLACE_45_SESSION_SUMMARY_EVERY_N_CYCLES", "240") or 240))
# Segundos entre cada consulta al relayer para estado del redeem (más bajo = confirmación más rápida).
REDEEM_STATUS_POLL_INTERVAL = max(1.0, min(10.0, float(os.getenv("PLACE_45_REDEEM_STATUS_POLL_INTERVAL", "2") or 2)))
# Timeout HTTP para Gamma API (get_market_info). Más bajo = fallo más rápido.
GAMMA_HTTP_TIMEOUT = max(5, min(30, int(os.getenv("PLACE_45_GAMMA_HTTP_TIMEOUT", "10") or 10)))
# Si el relayer devuelve 429 (límite diario), próximo ciclo redeem on-chain; no volver a relayer hasta pasado este cooldown.
AUTO_ONCHAIN_ON_429 = os.getenv("PLACE_45_AUTO_ONCHAIN_ON_429", "true").strip().lower() in ("true", "1", "yes")
REDEEM_ONCHAIN_COOLDOWN_SECONDS = max(0, int(os.getenv("PLACE_45_REDEEM_ONCHAIN_COOLDOWN_SECONDS", "3600") or 3600))  # 1 h por defecto
# Fallos consecutivos del relayer (cualquier error) antes de saltar a on-chain.
# 0 = desactivado. 3 = tras 3 fallos seguidos → on-chain automático.
REDEEM_FAILURES_BEFORE_ONCHAIN = max(0, int(os.getenv("PLACE_45_REDEEM_FAILURES_BEFORE_ONCHAIN", "3") or 3))
_use_onchain_next_redeem_pass = False
_onchain_until_ts = 0.0  # no intentar relayer hasta que time.time() > este valor
_relayer_consecutive_failures = 0  # reset en cada redeem exitoso
_redeem_lock: "asyncio.Lock | None" = None  # inicializado en run() para evitar doble ejecución
# Reserva mínima en CLOB: no colocar órdenes si el balance quedaría por debajo ($50 por defecto).
MIN_WALLET_RESERVE = max(1.0, min(1000.0, float(os.getenv("PLACE_45_MIN_WALLET_RESERVE", "50") or 50)))
PAUSE_FILE = os.path.join(PROJECT_ROOT, "data", "pause_place_45.txt")
PID_FILE = os.path.join(PROJECT_ROOT, "data", "place_45.pid")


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


def get_usdc_balance(wallet_address: str) -> float:
    """Obtiene saldo USDC.e en Polygon para la wallet (MetaMask EOA)."""
    try:
        from web3 import Web3
        w3 = get_polygon_w3()
        # ERC20 balanceOf
        data = "0x70a08231" + wallet_address[2:].zfill(64)
        result = w3.eth.call({"to": Web3.to_checksum_address(USDC_ADDRESS), "data": data})
        return int(result.hex(), 16) / 1e6
    except Exception:
        return -1.0


async def fetch_positions(wallet: str) -> list:
    """Obtener posiciones de la wallet desde Data API."""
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


_clob_bal_cache: tuple[float, float] = (-1.0, -1.0)
_clob_bal_cache_ts: float = 0.0
_CLOB_BAL_CACHE_TTL = 8.0  # segundos entre llamadas reales al CLOB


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
        b = int(bal.get("balance", "0")) / 1e6
        a = int(bal.get("allowance", "0")) / 1e6
        return (b, a)
    try:
        result = await asyncio.to_thread(_sync)
        _clob_bal_cache = result
        _clob_bal_cache_ts = now_mono
        return result
    except Exception:
        return (-1.0, -1.0)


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
    except Exception:
        return True  # Si no podemos verificar, asumimos OK y dejamos intentar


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
    """Return [currently_trading, next, after_that] 15m market timestamps.

    The slug timestamp is the START time of the market.
    """
    ts = REF_15M
    while ts < now_ts:
        ts += 900
    # ts = next market to start. ts-900 = currently trading market.
    return [ts - 900, ts, ts + 900]


_mkt_info_cache: dict[str, tuple[dict, float]] = {}
_MKT_INFO_TTL = 45.0  # s — los mercados 15m duran 900s, 45s de caché es seguro


async def get_market_info(slug: str, force: bool = False) -> dict:
    """Fetch market info from gamma API con caché TTL=45s. 3 intentos en timeout/5xx/ConnectError."""
    now_m = time.monotonic()
    if not force and slug in _mkt_info_cache:
        _cached, _ts = _mkt_info_cache[slug]
        if now_m - _ts < _MKT_INFO_TTL and not _cached.get("closed"):
            return _cached
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=GAMMA_HTTP_TIMEOUT) as c:
                r = await c.get(f"{GAMMA_URL}/events", params={"slug": slug})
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
                _mkt_info_cache[slug] = (result, now_m)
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
    if last_err:
        raise last_err
    raise ValueError(f"No event found for slug: {slug}")


def _update_kelly_from_balance(bal: float) -> None:
    """Recalcula BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN y MIN_WALLET_RESERVE
    con el balance actual. Llámalo cada vez que clob_bal se refresque."""
    global BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN, USABLE_BUDGET, MIN_WALLET_RESERVE
    if not KELLY_ENABLED or bal <= 0:
        return
    raw_budget = bal * KELLY_FRACTION
    budget = max(5.0, min(float(TOTAL_BUDGET), raw_budget))
    budget = round(budget, 2)
    BUDGET_PER_MARKET = budget
    SHARES_UP   = max(1, int((budget * PCT_UP)   / PRICE))
    SHARES_DOWN = max(1, int((budget * PCT_DOWN) / PRICE))
    USABLE_BUDGET = budget * MAX_MARKETS_EXPOSURE
    kelly_reserve_pct = max(0.0, 1.0 - KELLY_FRACTION * MAX_MARKETS_EXPOSURE)
    MIN_WALLET_RESERVE = max(5.0, round(bal * kelly_reserve_pct, 2))


def apply_kelly_sizing(usdc_balance: float) -> tuple[float, int, int]:
    """Calcula BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN usando Kelly empírico.

    Fórmula:
        bankroll = USDC.e MetaMask
        f*       = KELLY_FRACTION  (fracción por mercado; 0.15 = 15%)
        budget   = bankroll × f*   (acotado por TOTAL_BUDGET y mínimo $5)
        shares   = int(budget/2 / PRICE)

    Referencia: Becker 2025, Kelly empírico con ajuste Monte Carlo
    (CV_edge ≈ 0.40 → f_empirical ≈ f_kelly × 0.60 → default 0.15 ≈ half-Kelly).
    Con MAX_MARKETS_EXPOSURE=2 → exposición total = 2 × f* × bankroll.
    """
    if not KELLY_ENABLED or usdc_balance <= 0:
        return (BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN)

    raw_budget   = usdc_balance * KELLY_FRACTION
    budget       = max(5.0, min(float(TOTAL_BUDGET), raw_budget))
    budget       = round(budget, 2)
    shares_up    = max(1, int((budget * PCT_UP)   / PRICE))
    shares_down  = max(1, int((budget * PCT_DOWN) / PRICE))

    edge_pct     = ((1.0 - PRICE * 2) / (PRICE * 2)) * 100  # 11.1% si ambos lados llenan
    total_exp    = budget * MAX_MARKETS_EXPOSURE
    total_exp_pct= (total_exp / usdc_balance) * 100 if usdc_balance > 0 else 0

    # E[ROI] esperado por trade: P_BOTH * ganancia + (1-P_BOTH) * bail_loss
    # Ganancia si ambas llenan = (1 - 2P) / (2P)
    # Pérdida si solo una llena + bail-out = ((1-BAIL_PRICE)*0.95 - PRICE) / PRICE
    r_bail    = ((1.0 - BAIL_PRICE) * 0.95 - PRICE) / PRICE
    ev_trade  = P_BOTH_FILL_MODEL * (edge_pct / 100) + (1.0 - P_BOTH_FILL_MODEL) * r_bail
    ev_col    = C.G if ev_trade > 0 else C.R

    log.info("%s── Kelly Criterion ──────────────────────────────────%s", C.B, C.X)
    log.info(" Bankroll MetaMask : $%.2f USDC.e", usdc_balance)
    log.info(" Kelly f*          : %.0f%% por mercado  (env: PLACE_45_KELLY_FRACTION)", KELLY_FRACTION * 100)
    log.info(" Budget/mercado    : $%.2f  (= $%.2f × %.0f%%)", budget, usdc_balance, KELLY_FRACTION * 100)
    log.info(" Exposición total  : $%.2f  (%.0f%% bankroll, %d mercados máx)",
             total_exp, total_exp_pct, MAX_MARKETS_EXPOSURE)
    log.info(" Shares UP/DN      : %d + %d @ $%.2f", shares_up, shares_down, PRICE)
    log.info(" Edge si ambos     : +%.1f%%  (par completo @ $%.2f)", edge_pct, PRICE)
    log.info(" Bail si uno llena : %.1f%%  (vende a ~$%.3f @ bail=%.2f)",
             r_bail * 100, (1.0 - BAIL_PRICE) * 0.95, BAIL_PRICE)
    log.info(" %sE[ROI]/trade      : %+.2f%%  (p_fill=%.0f%% bail=%.2f)%s",
             ev_col, ev_trade * 100, P_BOTH_FILL_MODEL * 100, BAIL_PRICE, C.X)
    log.info("%s─────────────────────────────────────────────────────%s", C.B, C.X)

    return (budget, shares_up, shares_down)


def _get_private_key():
    """Obtiene POLYMARKET_PRIVATE_KEY de .env; sale con mensaje claro si falta o es placeholder."""
    pk = os.environ.get("POLYMARKET_PRIVATE_KEY", "").strip()
    if not pk or pk == "0xYOUR_PRIVATE_KEY_HERE":
        log.error(
            "POLYMARKET_PRIVATE_KEY no configurada. Edita .env en la raíz del proyecto "
            "y pon la clave privada de tu wallet (MetaMask: Cuenta → Detalles → Exportar clave privada)."
        )
        sys.exit(1)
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
        log.info("API credentials derived")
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
        log.warning("No builder credentials — auto-redeem disabled")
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
            else:
                hint = msg or "bad request — check allowance/balance (use USDC.e)"
        elif code == 429:
            hint = "rate limit — too many requests per day (~100 tx); will retry later"
        elif code == 401:
            hint = msg or "unauthorized — check API keys / relayer"
        elif code == 500 or (code and code >= 502):
            hint = msg or "server error — try again later"
        else:
            hint = msg or f"HTTP {code}"
        return f"{code}: {hint}"
    if "429" in str(e):
        return "429: rate limit — too many requests per day (~100 tx); will retry later"
    if "rate limit" in str(e).lower():
        return "rate limit — too many requests; will retry later"
    s = str(e).lower()
    # Error de red / timeout (PolyApiException status_code=None + "Request exc...")
    if "request exc" in s or ("connection" in s and "error" in s) or "timeout" in s:
        return "error de red — reintentar en próximo ciclo (comprueba conexión y allowance CLOB)"
    if "400" in str(e) or "allowance" in s or "balance" in s:
        if "allowance" in s:
            return "400: insufficient allowance — approve USDC.e on Polymarket (Settings → Approve)"
        if "balance" in s or "insufficient" in s:
            return "400: insufficient balance — deposit USDC.e on Polymarket (must be USDC.e, not native USDC)"
    return msg or type(e).__name__


def _stat_error(entry: dict) -> None:
    """Añade un error a SESSION_STATS con cap de 100 entradas (evita crecimiento ilimitado en sesiones largas)."""
    errs = SESSION_STATS["errors"]
    errs.append(entry)
    if len(errs) > 100:
        del errs[:-100]  # conservar solo los 100 más recientes


async def place_order(client, token_id: str, side_label: str, shares: float, price: float, fee_bps: int | None = None):
    """Place a single limit buy order. Retry x2 en errores de red. Si fee_bps se pasa (pre-fetch), no se llama get_fee_rate_bps."""
    from py_clob_client.order_builder.constants import BUY
    from py_clob_client.clob_types import OrderArgs, OrderType

    expiration = int(time.time()) + 3600
    if fee_bps is None:
        fee_bps = get_fee_rate_bps(token_id, client)
    order_args = OrderArgs(
        token_id=token_id,
        price=price,
        size=round(shares, 1),
        side=BUY,
        expiration=expiration,
        fee_rate_bps=fee_bps,
    )
    _MAX_ATTEMPTS = 3
    for _attempt in range(_MAX_ATTEMPTS):
        try:
            signed = client.create_order(order_args)
            result = client.post_order(signed, OrderType.GTD)
            oid = result.get("orderID", result.get("id", ""))
            if oid:
                cost = shares * price
                SESSION_STATS["orders_placed"] += 1
                SESSION_STATS["total_cost_estimate"] += cost
                retry_s = f" (retry {_attempt})" if _attempt else ""
                log.info(" %s[BUY]%s %s %.0f @ %.2f [%s] cost=$%.2f%s%s",
                         C.COMPRA, C.X, side_label, shares, price, oid[:12], cost, retry_s, C.X)
                log.debug("[ORDER_PLACED] side=%s shares=%.0f price=%.2f order_id=%s cost=$%.2f",
                          side_label.strip(), shares, price, oid, cost)
                _dashboard.push_event(
                    f"BUY {side_label.strip():4s} {shares:.0f} @ {price:.2f}  cost=${cost:.2f}  [{oid[:10]}]",
                    kind="buy",
                )
                return oid
            else:
                SESSION_STATS["orders_failed"] += 1
                _stat_error({"type": "no_order_id", "side": side_label, "result": str(result)[:200]})
                log.warning(" [BUY] %s — no order ID", side_label)
                return None
        except Exception as e:
            err_msg = _simple_error(e)
            _retryable = ("error de red" in err_msg or "timeout" in err_msg.lower()
                          or "connection" in err_msg.lower() or "429" in err_msg)
            if _retryable and _attempt < _MAX_ATTEMPTS - 1:
                _wait = 0.15 * (2 ** _attempt)  # 0.15s, 0.30s
                log.debug(" [RETRY %d/%d] %s — %s (%.2fs)", _attempt + 2, _MAX_ATTEMPTS,
                          side_label.strip(), err_msg[:60], _wait)
                await asyncio.sleep(_wait)
                continue
            SESSION_STATS["orders_failed"] += 1
            _stat_error({"type": "place_order", "side": side_label, "error": err_msg,
                         "attempts": _attempt + 1})
            log.error(" [BUY FAILED] %s — %s", side_label, err_msg)
            fee_hint = get_fee_rejection_hint(err_msg)
            if fee_hint:
                log.info("  → %s", fee_hint)
            log.debug("[ERROR] place_order %s: %s\n%s", side_label, e, traceback.format_exc())
            return None
    return None


# Bid mínimo aceptable en bail-out. Si el bid cae por debajo de este valor,
# el mercado ya se ha decidido casi al 100% y la posición vale cero. Aún vendemos
# para recuperar lo poco que quede, pero logueamos un ALERTA.
MIN_BAIL_BID = float(os.getenv("PLACE_45_MIN_BAIL_BID", "0.04"))


async def sell_at_bid(
    client,
    token_id: str,
    shares: float,
    side_label: str,
    ws_bid: float | None = None,  # bid del WS (evita REST get_order_book, ahorra ~200ms)
) -> str | None:
    """Place a limit SELL at the current best bid.
    Si ws_bid está disponible lo usa directamente (0ms). Si no, fallback a REST (~200ms).
    """
    from py_clob_client.order_builder.constants import SELL
    from py_clob_client.clob_types import OrderArgs, OrderType

    try:
        if shares < 0.5:
            log.warning(" [SELL] %s — insufficient shares", side_label)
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
                log.warning(" [SELL] %s — no bids", side_label)
                return None
            best_bid = float(book.bids[0].price)

        if best_bid is None or best_bid <= 0:
            log.warning(" [SELL] %s — invalid bid", side_label)
            return None

        cost_est = shares * PRICE
        pnl_est  = (best_bid - PRICE) * shares

        if best_bid < MIN_BAIL_BID:
            log.warning(
                " %s[BAIL TARDÍO]%s %s bid=%.3f < mín %.2f — mercado ya resuelto (~%.0f%% perdido). "
                "Vendiendo igual para recuperar $%.2f.",
                C.R, C.X, side_label, best_bid, MIN_BAIL_BID,
                abs(pnl_est / cost_est * 100) if cost_est > 0 else 0,
                best_bid * shares,
            )
        else:
            log.info(" [SELL] %s %.0f @ %.2f est. PnL $%.2f", side_label, shares, best_bid, pnl_est)
        log.debug("[BAIL_SELL] side=%s shares=%.0f bid=%.4f pnl_est=$%.2f",
                  side_label, shares, best_bid, pnl_est)

        # 2. Crear y enviar orden (fee_rate_bps requerido en mercados fee-enabled desde feb 2026)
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
            log.info(" %s[SELL]%s [%s] est. PnL $%.2f", C.VENTA, C.X, oid[:12], pnl_est)
            return oid
        else:
            _stat_error({"type": "sell_no_order_id", "side": side_label})
            log.warning(" [SELL] %s — no order ID", side_label)
    except Exception as e:
        err_str = str(e)
        if "not enough balance" in err_str.lower() or "allowance" in err_str.lower():
            hint = "400: sin allowance CTF — ejecuta: python scripts/approve_allowance.py"
            log.warning(" ⚠ ACCIÓN REQUERIDA: python scripts/approve_allowance.py")
        elif "400" in err_str or getattr(e, "status_code", None) == 400:
            hint = "400: venta rechazada — mercado cerrado, tamaño mínimo o book cambiado"
        elif "429" in err_str or getattr(e, "status_code", None) == 429:
            hint = "429: rate limit — reintentar más tarde"
        else:
            hint = _simple_error(e) or "venta rechazada"
        log.error(" [SELL FAILED] %s — %s", side_label, hint)
        fee_hint = get_fee_rejection_hint(hint)
        if fee_hint:
            log.info("  → %s", fee_hint)
        _stat_error({"type": "sell", "side": side_label, "error": hint[:200]})
        log.debug("[ERROR] sell_at_bid %s: %s\n%s", side_label, e, traceback.format_exc())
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
                log.info(" Cancelled %d order(s)", len(to_cancel))
            return
        except Exception as e:
            _stat_error({"type": "cancel", "error": str(e)})
            log.error(" Error cancelling: %s", e)
            if attempt == 0 and ("timeout" in str(e).lower() or "connection" in str(e).lower() or "429" in str(e)):
                log.debug(" Reintento cancel en 0.5s")
                await asyncio.sleep(0.5)
                continue
            log.debug("[ERROR] cancel_market_orders: %s\n%s", e, traceback.format_exc())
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
):
    """Si un lado supera BAIL_PRICE y el otro no llenó → cancel + sell.

    Señales de bail (en orden de prioridad):
    1. [BAIL-BTC]  — precio BTC movió >=BAIL_BTC_PCT% contra la posición
                     (RTDS Binance/Chainlink, LLEGA ANTES que el libro CLOB).
    2. [BAIL-OUT]  — ask del lado ganador > BAIL_PRICE en el libro CLOB.
    """
    for ts, info in list(past_markets.items()):
        if info.get("bailed") or info.get("redeemed"):
            continue

        up_token = info.get("up_token", "")
        dn_token = info.get("dn_token", "")
        if not up_token or not dn_token:
            continue

        if info.get("closed"):
            continue  # already resolved, redeem handles it

        # ----------------------------------------------------------------
        # Señal 1: precio BTC via RTDS (señal adelantada)
        # ----------------------------------------------------------------
        btc_bail_triggered = False
        btc_bail_side: str | None = None  # "UP" o "DN" = qué token vender

        if btc_feed is not None and BAIL_BTC_PCT > 0:
            btc_open = info.get("btc_open_price")
            if btc_open and btc_open > 0:
                btc_current = btc_feed.best_price()
                if btc_current is not None:
                    pct = (btc_current - btc_open) / btc_open * 100.0
                    # Para saber qué posición tenemos, miramos el caché si existe
                    up_bal_cached = info.get("up_bal", -1)
                    dn_bal_cached = info.get("dn_bal", -1)
                    # Sólo actuar si ya sabemos que tenemos UNA sola leg
                    # (la otra nunca llenó o fue bailed). Usamos caché de sesión.
                    if up_bal_cached > 0.5 and dn_bal_cached == 0:
                        # Tenemos UP, queremos que BTC suba → si BTC bajó, bail UP
                        if pct <= -BAIL_BTC_PCT:
                            btc_bail_triggered = True
                            btc_bail_side = "UP"
                            log.warning(
                                " %s[BAIL-BTC]%s BTC cayó %.2f%% desde apertura ($%.0f→$%.0f) "
                                "— bail UP adelantado (límite=%.1f%%)",
                                C.R, C.X, abs(pct), btc_open, btc_current, BAIL_BTC_PCT,
                            )
                    elif dn_bal_cached > 0.5 and up_bal_cached == 0:
                        # Tenemos DN, queremos que BTC baje → si BTC subió, bail DN
                        if pct >= BAIL_BTC_PCT:
                            btc_bail_triggered = True
                            btc_bail_side = "DN"
                            log.warning(
                                " %s[BAIL-BTC]%s BTC subió %.2f%% desde apertura ($%.0f→$%.0f) "
                                "— bail DN adelantado (límite=%.1f%%)",
                                C.R, C.X, pct, btc_open, btc_current, BAIL_BTC_PCT,
                            )

        # ----------------------------------------------------------------
        # Señal 2: precios del libro CLOB (best_bid_ask ahora en caché directa)
        # ----------------------------------------------------------------
        up_ask = ws_feed.get_best_ask(up_token)
        dn_ask = ws_feed.get_best_ask(dn_token)

        clob_bail_needed = (
            (up_ask is not None and up_ask >= BAIL_PRICE) or
            (dn_ask is not None and dn_ask >= BAIL_PRICE)
        )

        if not btc_bail_triggered and not clob_bail_needed:
            continue  # ninguna señal activa

        # Par-completo: ambas legs en cartera → ningún bail CLOB aplica (ambas condiciones
        # requieren un lado vacío). Usar caché para evitar 2 API calls/ciclo innecesarios
        # durante la resolución de un par (cuando el precio ganador sube hacia 1.0).
        _up_cached = info.get("up_bal", -1)
        _dn_cached = info.get("dn_bal", -1)
        if not btc_bail_triggered and _up_cached > 0.5 and _dn_cached > 0.5:
            continue  # par completo conocido — no hay bail que ejecutar

        # ----------------------------------------------------------------
        # Obtener balances en paralelo (ambas llamadas simultáneas, ~200ms → 0ms extra)
        # ----------------------------------------------------------------
        try:
            up_bal, dn_bal = await asyncio.gather(
                check_token_balance(client, up_token),
                check_token_balance(client, dn_token),
            )
        except Exception:
            continue

        # Si ambas legs tienen saldo: es un par completo — no bail, sólo actualizar caché
        if not btc_bail_triggered and up_bal > 0.5 and dn_bal > 0.5:
            info["up_bal"] = up_bal
            info["dn_bal"] = dn_bal
            continue

        # Guardar en caché para la señal BTC del próximo ciclo
        info["up_bal"] = up_bal
        info["dn_bal"] = dn_bal

        bail = False
        _title_short = info.get("title", "")[:35] or f"ts={ts}"

        # ---- Bail-BTC (señal adelantada) ----
        if btc_bail_triggered:
            if btc_bail_side == "UP" and up_bal >= 0.5:
                info["bailed"] = True  # marcar ANTES del await para evitar double-bail
                SESSION_STATS["bail_outs"] += 1
                _alert(f"🔴 [15m] BAIL-BTC UP {up_bal:.0f}sh — {_title_short} (bail #{SESSION_STATS['bail_outs']})", "warn", "place_45")
                _dashboard.push_event(f"BAIL-BTC → SELL UP {up_bal:.0f}", kind="bail")
                bail = await _do_bail(client, ws_feed, up_token, dn_token, up_token, "UP", up_bal)
                if not bail:
                    _alert(f"🚨 [15m] BAIL-OUT FALLIDO (UP) — venta no ejecutada para {_title_short}", "error", "place_45")
            elif btc_bail_side == "DN" and dn_bal >= 0.5:
                info["bailed"] = True
                SESSION_STATS["bail_outs"] += 1
                _alert(f"🔴 [15m] BAIL-BTC DN {dn_bal:.0f}sh — {_title_short} (bail #{SESSION_STATS['bail_outs']})", "warn", "place_45")
                _dashboard.push_event(f"BAIL-BTC → SELL DN {dn_bal:.0f}", kind="bail")
                bail = await _do_bail(client, ws_feed, up_token, dn_token, dn_token, "DN", dn_bal)
                if not bail:
                    _alert(f"🚨 [15m] BAIL-OUT FALLIDO (DN) — venta no ejecutada para {_title_short}", "error", "place_45")

        # ---- Bail-CLOB (señal libro) — sólo si BTC no lo resolvió ya ----
        if not bail and clob_bail_needed:
            if dn_ask is not None and dn_ask >= BAIL_PRICE and dn_bal == 0 and up_bal >= 0.5:
                info["bailed"] = True
                SESSION_STATS["bail_outs"] += 1
                _alert(f"🔴 [15m] BAIL-OUT UP {up_bal:.0f}sh (DN ask={dn_ask:.2f}) — {_title_short}", "warn", "place_45")
                if dn_ask > 0.85:
                    log.warning(" %s[BAIL-OUT TARDÍO]%s DN ask=%.2f — mercado casi resuelto, bid perdedor ~$%.2f",
                                C.R, C.X, dn_ask, max(0.0, 1.0 - dn_ask - 0.03))
                log.info(" [BAIL-OUT] Selling UP %.0f (DN ask=%.2f>=%.2f)", up_bal, dn_ask, BAIL_PRICE)
                log.debug("[BAIL_OUT] reason=DN_winning ts=%d up_bal=%.0f dn_ask=%.3f", ts, up_bal, dn_ask)
                _dashboard.push_event(f"BAIL-OUT → SELL UP {up_bal:.0f} (DN ask={dn_ask:.2f}>={BAIL_PRICE:.2f})", kind="bail")
                bail = await _do_bail(client, ws_feed, up_token, dn_token, up_token, "UP", up_bal)
                if not bail:
                    _alert(f"🚨 [15m] BAIL-OUT FALLIDO (UP CLOB) — venta no ejecutada para {_title_short}", "error", "place_45")
            elif up_ask is not None and up_ask >= BAIL_PRICE and up_bal == 0 and dn_bal >= 0.5:
                info["bailed"] = True
                SESSION_STATS["bail_outs"] += 1
                _alert(f"🔴 [15m] BAIL-OUT DN {dn_bal:.0f}sh (UP ask={up_ask:.2f}) — {_title_short}", "warn", "place_45")
                if up_ask > 0.85:
                    log.warning(" %s[BAIL-OUT TARDÍO]%s UP ask=%.2f — mercado casi resuelto, bid perdedor ~$%.2f",
                                C.R, C.X, up_ask, max(0.0, 1.0 - up_ask - 0.03))
                log.info(" [BAIL-OUT] Selling DN %.0f (UP ask=%.2f>=%.2f)", dn_bal, up_ask, BAIL_PRICE)
                log.debug("[BAIL_OUT] reason=UP_winning ts=%d dn_bal=%.0f up_ask=%.3f", ts, dn_bal, up_ask)
                _dashboard.push_event(f"BAIL-OUT → SELL DN {dn_bal:.0f} (UP ask={up_ask:.2f}>={BAIL_PRICE:.2f})", kind="bail")
                bail = await _do_bail(client, ws_feed, up_token, dn_token, dn_token, "DN", dn_bal)
                if not bail:
                    _alert(f"🚨 [15m] BAIL-OUT FALLIDO (DN CLOB) — venta no ejecutada para {_title_short}", "error", "place_45")

        if bail and SESSION_STATS["bail_outs"] >= 3 and SESSION_STATS["bail_outs"] % 3 == 0:
            _alert(f"🚨 [15m] Racha de {SESSION_STATS['bail_outs']} bail-outs en esta sesión — considera pausar y revisar", "error", "place_45")


async def redeem_market(relayer, condition_id: str, neg_risk: bool,
                        pending_tx_id: str | None = None) -> tuple[bool, str | None, str | None]:
    """Redeem resolved positions via gasless relayer.
    Returns (ok, err_code, tx_id).
    - ok=True  → redeemed.
    - err_code='429' → rate limit.
    - ok=False, tx_id set → sent but timed out; caller should track tx_id and retry status next cycle.
    """
    from web3 import Web3
    from eth_abi import encode
    from py_builder_relayer_client.models import SafeTransaction, OperationType

    if neg_risk:
        # NegRiskAdapter.redeemPositions(bytes32, uint256[])
        NEG_RISK_ADAPTER = "0xd91E80cF2E7be2e162c6513ceD06f1dD0dA35296"
        cond_bytes = bytes.fromhex(condition_id[2:] if condition_id.startswith("0x") else condition_id)
        max_uint = 2**256 - 1
        selector = Web3.keccak(text="redeemPositions(bytes32,uint256[])")[:4]
        params = encode(["bytes32", "uint256[]"], [cond_bytes, [max_uint, max_uint]])
        target = NEG_RISK_ADAPTER
    else:
        # CTF.redeemPositions(address, bytes32, bytes32, uint256[])
        cond_bytes = bytes.fromhex(condition_id[2:] if condition_id.startswith("0x") else condition_id)
        selector = Web3.keccak(text="redeemPositions(address,bytes32,bytes32,uint256[])")[:4]
        params = encode(
            ["address", "bytes32", "bytes32", "uint256[]"],
            [USDC_ADDRESS, b"\x00" * 32, cond_bytes, [1, 2]],
        )
        target = CTF_ADDRESS

    calldata = "0x" + (selector + params).hex()
    tx = SafeTransaction(to=target, operation=OperationType.Call, data=calldata, value="0")

    # Número de intentos de estado: 60 × poll_interval (default 1 s = 60 s total)
    MAX_POLL = 60

    try:
        # Si ya teníamos un tx_id pendiente del ciclo anterior, solo verificar estado
        if pending_tx_id:
            tx_id = pending_tx_id
            log.debug("[REDEEM] Verificando tx pendiente %s", tx_id)
        else:
            resp = relayer.execute([tx], "Redeem positions")
            tx_id = resp.transaction_id
            log.info(" [REDEEM] Sent: %s (1 tx)", tx_id)

        for _ in range(MAX_POLL):
            await asyncio.sleep(REDEEM_STATUS_POLL_INTERVAL)
            status = relayer.get_transaction(tx_id)
            if isinstance(status, list):
                status = status[0]
            state = status.get("state", "")
            if "CONFIRMED" in state:
                log.info(" %s[REDEEM]%s Confirmed", C.REDEEM, C.X)
                return True, None, None
            if "FAILED" in state or "INVALID" in state:
                err = (status.get("errorMsg") or status.get("error") or "unknown")[:55]
                _stat_error({"type": "redeem_failed", "error": err})
                log.error(" [REDEEM FAILED] — %s", err)
                return False, None, None

        # Timeout: devolvemos el tx_id para que el caller lo reintente sin re-enviar
        _stat_error({"type": "redeem_timeout", "error": f"timeout tx={tx_id[:16]}"})
        log.warning(" [REDEEM] Timeout esperando confirmación — reintentando estado en el próximo ciclo (tx=%s)", tx_id[:16])
        return False, None, tx_id

    except Exception as e:
        err_text = _simple_error(e)
        _stat_error({"type": "redeem", "error": err_text})
        err_code = "429" if err_text.startswith("429:") else None
        if err_code:
            log.warning(" [REDEEM] — Not possible yet, will retry (próximo ciclo on-chain si activo)")
        else:
            log.error(" [REDEEM ERROR] — %s", err_text)
        log.debug("[ERROR] redeem_market: %s\n%s", e, traceback.format_exc())
        return False, err_code, None


async def check_token_balance(client, token_id: str) -> float:
    """Check CTF token balance via CLOB API (returns shares). Async para no bloquear el event loop."""
    def _sync():
        from py_clob_client.clob_types import BalanceAllowanceParams, AssetType
        bal = client.get_balance_allowance(
            BalanceAllowanceParams(asset_type=AssetType.CONDITIONAL, token_id=token_id, signature_type=0)
        )
        return int(bal.get("balance", "0")) / 1e6
    try:
        return await asyncio.to_thread(_sync)
    except Exception:
        return 0.0


async def try_redeem_all(client, relayer, past_markets: dict):
    """Redeem: relayer por defecto; si 429 o N fallos consecutivos, on-chain automático."""
    global _use_onchain_next_redeem_pass, _onchain_until_ts, _relayer_consecutive_failures

    if _redeem_lock is not None and _redeem_lock.locked():
        log.debug("[REDEEM] pasada anterior aún en curso — saltando")
        return

    _lock_ctx = _redeem_lock if _redeem_lock is not None else None
    if _lock_ctx is not None:
        await _lock_ctx.acquire()
    try:
        await _try_redeem_all_inner(client, relayer, past_markets)
    finally:
        if _lock_ctx is not None and _lock_ctx.locked():
            _lock_ctx.release()


async def _try_redeem_all_inner(client, relayer, past_markets: dict):
    """Lógica interna de redeem (llamada bajo _redeem_lock)."""
    global _use_onchain_next_redeem_pass, _onchain_until_ts, _relayer_consecutive_failures

    now_ts = time.time()
    if _use_onchain_next_redeem_pass or now_ts < _onchain_until_ts:
        if _use_onchain_next_redeem_pass:
            _onchain_until_ts = now_ts + REDEEM_ONCHAIN_COOLDOWN_SECONDS
            log.info(" [REDEEM] On-chain activado (cooldown %ds) — luego relayer", REDEEM_ONCHAIN_COOLDOWN_SECONDS)
        _use_onchain_next_redeem_pass = False
        _relayer_consecutive_failures = 0  # reset: se dará otra oportunidad al relayer tras el cooldown
        redeemed = []
        redeemed_this_run = 0
        attempted = 0
        for ts, info in list(past_markets.items()):
            if MAX_REDEEMS_PER_RUN and redeemed_this_run >= MAX_REDEEMS_PER_RUN:
                break
            if info.get("redeemed"):
                continue
            slug = f"btc-updown-15m-{ts}"
            # Fallback temporal: 2 min tras el cierre esperado, forzar closed=True
            market_end_ts = ts + 900
            if not info.get("closed") and now_ts > market_end_ts + 120:
                info["closed"] = True
                log.debug("[REDEEM] Mercado %s forzado closed por tiempo (on-chain path)", slug)
            if info.get("closed") and info.get("up_token") and info.get("dn_token"):
                mkt = info
            else:
                try:
                    mkt = await get_market_info(slug)
                except Exception:
                    continue
                info["closed"] = mkt["closed"]
                if not mkt["closed"]:
                    continue
            up_bal, dn_bal = await asyncio.gather(
                check_token_balance(client, mkt["up_token"]),
                check_token_balance(client, mkt["dn_token"]),
            )
            if up_bal <= 0 and dn_bal <= 0:
                info["redeemed"] = True
                continue

            # --- Fill classification (una sola vez — fill_classified evita doble conteo) ---
            if not info.get("bailed") and not info.get("fill_classified"):
                info["fill_classified"] = True
                if up_bal > 0 and dn_bal > 0:
                    SESSION_STATS["pairs_both_filled"] += 1
                    log.info(" [FILL] PAR COMPLETO — UP=%.1f DN=%.1f → par llenado (%s)",
                             up_bal, dn_bal, mkt.get("title", slug)[:40])
                    log.debug("[FILL_BOTH] ts=%d up=%.1f dn=%.1f", ts, up_bal, dn_bal)
                else:
                    SESSION_STATS["pairs_one_filled"] += 1
                    filled_side  = "UP"  if up_bal > 0 else "DN"
                    missing_side = "DN"  if up_bal > 0 else "UP"
                    log.info(" [FILL] SINGLE LEG — solo %s llenó (%.1f shares), %s sin balance",
                             filled_side, max(up_bal, dn_bal), missing_side)
                    log.debug("[FILL_ONE] ts=%d filled=%s bal=%.1f", ts, filled_side, max(up_bal, dn_bal))

            winning_shares = max(up_bal, dn_bal)
            cost_est = (up_bal + dn_bal) * PRICE
            gain_est = winning_shares * 1.0 - cost_est
            log.info(" [REDEEM] %s (UP=%.1f, DN=%.1f) est. gain=$%.2f → on-chain",
                     mkt.get("title", slug)[:50], up_bal, dn_bal, gain_est)
            cond_id_oc = mkt.get("conditionId") or mkt.get("condition_id") or info.get("condition_id", "")
            if not cond_id_oc:
                log.warning(" [REDEEM] condition_id vacío para %s — saltando (on-chain)", slug)
                continue
            attempted += 1
            try:
                from src.redeem_onchain import redeem_one_market_onchain
                loop = asyncio.get_event_loop()
                ok_onchain, tx_hash, gas_pol = await loop.run_in_executor(
                    None,
                    lambda cid=cond_id_oc, neg=mkt.get("neg_risk", False): redeem_one_market_onchain(cid, neg),
                )
                if ok_onchain:
                    SESSION_STATS["redemptions"] += 1
                    SESSION_STATS["total_gain_estimate"] += gain_est
                    info["redeemed"] = True
                    redeemed.append(ts)
                    redeemed_this_run += 1
                    gas_str = f" gas {gas_pol:.4f} POL" if gas_pol else ""
                    log.info(" %s[REDEEM on-chain]%s gain=$%.2f%s (1 tx)", C.REDEEM, C.X, gain_est, gas_str)
                else:
                    SESSION_STATS["redeem_failed"] += 1
                    log.warning(" [REDEEM] On-chain falló para este mercado")
            except Exception as e:
                SESSION_STATS["redeem_failed"] += 1
                log.warning(" [REDEEM] On-chain error: %s", e)
            if RELAYER_DELAY_BETWEEN_REDEEMS > 0:
                await asyncio.sleep(RELAYER_DELAY_BETWEEN_REDEEMS)
        if redeemed:
            log.info(" Redeemed %d market(s) on-chain (%d tx)", len(redeemed), attempted)
        elif attempted > 0:
            log.info(" Redeem pass (on-chain): 0 ok (%d tx)", attempted)
        return

    if not relayer:
        return

    redeemed = []
    redeemed_this_run = 0
    attempted = 0
    _pass_had_failure = False  # para contar fallos por pasada, no por mercado
    for ts, info in list(past_markets.items()):
        if MAX_REDEEMS_PER_RUN and redeemed_this_run >= MAX_REDEEMS_PER_RUN:
            log.info(" [REDEEM] límite por pasada (%d), resto en siguiente ciclo (0 tx esta pasada)", MAX_REDEEMS_PER_RUN)
            break
        if info.get("redeemed"):
            continue

        slug = f"btc-updown-15m-{ts}"

        # Fallback temporal: si han pasado 2 min desde el cierre esperado, forzar closed=True
        # sin depender del Gamma API (puede tardar 15-60 min en actualizarse)
        market_end_ts = ts + 900
        if not info.get("closed") and now_ts > market_end_ts + 120:
            info["closed"] = True
            log.debug("[REDEEM] Mercado %s forzado closed por tiempo (end=%d now=%d)",
                      slug, market_end_ts, int(now_ts))

        # Si el WS ya marcó el mercado como cerrado (market_resolved event),
        # o una pasada anterior lo confirmó via Gamma, usamos el token cacheado
        # sin hacer la llamada a Gamma API (ahorra N calls por pasada).
        if info.get("closed") and info.get("up_token") and info.get("dn_token"):
            mkt = info  # usar datos cacheados: up_token, dn_token, conditionId, neg_risk
        else:
            try:
                mkt = await get_market_info(slug)
            except Exception:
                continue
            info["closed"] = mkt["closed"]
            if not mkt["closed"]:
                continue  # not resolved yet

        up_bal, dn_bal = await asyncio.gather(
            check_token_balance(client, mkt["up_token"]),
            check_token_balance(client, mkt["dn_token"]),
        )

        if up_bal <= 0 and dn_bal <= 0:
            info["redeemed"] = True
            continue

        # fill_classified evita doble conteo si el redeem falla y se reintenta
        if not info.get("bailed") and not info.get("fill_classified"):
            info["fill_classified"] = True
            if up_bal > 0 and dn_bal > 0:
                SESSION_STATS["pairs_both_filled"] += 1
                log.debug("[FILL_BOTH] ts=%d up=%.1f dn=%.1f", ts, up_bal, dn_bal)
            else:
                SESSION_STATS["pairs_one_filled"] += 1
                log.debug("[FILL_ONE] ts=%d filled=%s bal=%.1f", ts, "UP" if up_bal > 0 else "DN", max(up_bal, dn_bal))

        winning_shares = max(up_bal, dn_bal)
        cost_est = (up_bal + dn_bal) * PRICE
        gain_est = winning_shares * 1.0 - cost_est
        log.info(" [REDEEM] %s (UP=%.1f, DN=%.1f) est. gain=$%.2f",
                 mkt.get("title", slug)[:50], up_bal, dn_bal, gain_est)
        log.debug("[REDEEM] slug=%s up_bal=%.1f dn_bal=%.1f cost_est=$%.2f gain_est=$%.2f",
                  slug, up_bal, dn_bal, cost_est, gain_est)

        cond_id = mkt.get("conditionId") or mkt.get("condition_id") or info.get("condition_id", "")
        if not cond_id:
            log.warning(" [REDEEM] condition_id vacío para %s — saltando", slug)
            continue
        attempted += 1
        pending_tx = info.get("pending_tx_id")
        ok, err_code, new_tx_id = await redeem_market(
            relayer, cond_id, mkt.get("neg_risk", False),
            pending_tx_id=pending_tx,
        )
        if ok:
            SESSION_STATS["redemptions"] += 1
            SESSION_STATS["total_gain_estimate"] += gain_est
            info["redeemed"] = True
            info.pop("pending_tx_id", None)
            redeemed.append(ts)
            redeemed_this_run += 1
            _relayer_consecutive_failures = 0  # reset en éxito
            log.info(" %s[REDEEM]%s gain=$%.2f | total est=$%.2f (1 tx)", C.REDEEM, C.X, gain_est, SESSION_STATS["total_gain_estimate"])
        elif new_tx_id:
            # Timeout: la tx está en vuelo — guardar ID para verificar en el próximo ciclo sin re-enviar
            info["pending_tx_id"] = new_tx_id
            log.debug("[REDEEM] tx pendiente guardado: %s", new_tx_id[:20])
        else:
            info.pop("pending_tx_id", None)
            SESSION_STATS["redeem_failed"] += 1
            _pass_had_failure = True  # el contador se incrementa al final de la pasada
            if err_code == "429" and AUTO_ONCHAIN_ON_429:
                _use_onchain_next_redeem_pass = True
                _relayer_consecutive_failures = 0
                log.warning(" [REDEEM] Relayer límite diario (429) — próximo ciclo redeem on-chain")
            else:
                log.warning(" [REDEEM] fallo relayer (err=%s)", err_code or "unknown")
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
                " [REDEEM] %d pasadas fallidas relayer — cambiando a on-chain (cooldown %ds)",
                REDEEM_FAILURES_BEFORE_ONCHAIN, REDEEM_ONCHAIN_COOLDOWN_SECONDS,
            )
            _alert(f"⚠️ [15m] Relayer falló {REDEEM_FAILURES_BEFORE_ONCHAIN} pasadas seguidas — redeem on-chain activado", "warn", "place_45")
    elif redeemed:
        _relayer_consecutive_failures = 0

    if redeemed:
        log.info(" Redeemed %d market(s) (%d tx)", len(redeemed), attempted)
    elif attempted > 0:
        log.info(" Redeem pass: 0 ok (%d tx)", attempted)


SUMMARY_SEP = "======================================================="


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


_last_summary_error_count = 0  # para no repetir errores ya reportados

import re as _re_mod
_ANSI_RE = _re_mod.compile(r'\x1b\[[0-9;]*m')
_BOX_W   = 55   # visible chars between │ and │


def _box_line(text: str) -> str:
    """Pad text (may contain ANSI codes) to _BOX_W visible chars, then reset."""
    vis = len(_ANSI_RE.sub('', text))
    return text + C.X + ' ' * max(0, _BOX_W - vis)


def _bl(text: str) -> None:
    """Log one content line inside the summary box."""
    log.info("%s│%s│%s", C.B, _box_line(text), C.B + C.X)


def _short_market_title(title: str) -> str:
    """Extrae solo el horario del título. Ej: '1:15PM-1:30PM' de 'Bitcoin Up or Down - Feb 20, 1:15PM-1:30PM ET'."""
    m = _re_mod.search(r"\d{1,2}:\d{2}[AP]M[-–]\d{1,2}:\d{2}[AP]M", title)
    return m.group(0) if m else title[:30]


def _merge_positions(positions: list, slug_prefix: str = "btc-updown-15m") -> list[dict]:
    """Agrupa posiciones UP+DN del mismo mercado. Filtra por slug_prefix (solo 15m)."""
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

    _roi            = None
    _baseline_total = None
    try:
        from src.bot.balance_log import update_bot_balance, get_roi, get_bot_balance
        update_bot_balance("place_45", usdc if usdc >= 0 else None, total, len(positions))
        _roi = get_roi(total)
        _bb  = get_bot_balance("place_45")
        if _bb and _bb.get("baseline_total"):
            _baseline_total = float(_bb["baseline_total"])
    except Exception:
        pass

    now_dt  = datetime.now(timezone(timedelta(hours=1)))
    ts_str  = now_dt.strftime("%d %b %Y · %H:%M")
    top_fill = f"─── SESSION SUMMARY [15m] · {ts_str} " + "─" * max(0, _BOX_W - 28 - len(ts_str))

    log.info("")
    log.info("%s┌%s┐%s", C.B, top_fill, C.X)

    # ── BALANCE ─────────────────────────────────────────────────────────────
    _sect("Balance")
    usdc_str  = f"${usdc:,.2f}"  if usdc >= 0 else "—"
    total_str = f"${total:,.2f}" if usdc >= 0 else f"~${total:,.2f}"
    _bl(f"   {'USDC.e':<16} {C.Y}{usdc_str}{C.X}")
    _bl(f"   {'Posiciones':<16} {C.Y}${pos_val:,.2f}{C.X}  ({n_mkts} mercados)")
    _bl(f"   {'─' * (_BOX_W - 4)}")
    _bl(f"   {'Total':<16} {C.Y}{total_str}{C.X}")

    # ── RENDIMIENTO / ROI ───────────────────────────────────────────────────
    gain_est  = SESSION_STATS.get("total_gain_estimate", 0.0)
    cost_est  = SESSION_STATS.get("total_cost_estimate", 0.0)
    has_perf  = _roi or (_baseline_total is not None) or gain_est > 0
    if has_perf:
        _sect("Rendimiento")
        if gain_est > 0 or cost_est > 0:
            ses_col  = C.G if gain_est >= 0 else C.R
            ses_sign = "+" if gain_est >= 0 else ""
            _bl(f"   {'Est. sesión':<16} {ses_col}{ses_sign}${gain_est:.2f}{C.X}")
        if _baseline_total is not None and _baseline_total > 0 and total > 0:
            ses_pnl = total - _baseline_total
            ses_pct = 100.0 * ses_pnl / _baseline_total
            col  = C.G if ses_pnl >= 0 else C.R
            sign = "+" if ses_pnl >= 0 else ""
            arr  = "▲" if ses_pnl >= 0 else "▼"
            _bl(f"   {arr} {'Desde inicio':<14} {col}{sign}${ses_pnl:.2f}  ({sign}{ses_pct:.1f}%){C.X}")
        if _roi:
            pnl_col = C.G if _roi["pnl"] >= 0 else C.R
            sign    = "+" if _roi["pnl"] >= 0 else ""
            arr     = "▲" if _roi["pnl"] >= 0 else "▼"
            _bl(f"   {arr} {'Desde ' + _roi['start_date']:<14} {pnl_col}{sign}${_roi['pnl']:.2f}  ({sign}{_roi['roi_pct']:.1f}%){C.X}")

    # ── ACTIVIDAD ───────────────────────────────────────────────────────────
    _sect("Actividad")
    o_ok      = SESSION_STATS["orders_placed"]
    o_err     = SESSION_STATS["orders_failed"]
    bails     = SESSION_STATS.get("bail_outs", 0)
    r_ok      = SESSION_STATS.get("redemptions", 0)
    r_err     = SESSION_STATS.get("redeem_failed", 0)
    o_col     = C.G if o_err == 0 else C.Y
    r_col     = C.C if r_err == 0 else C.Y
    bail_col  = C.G if bails == 0 else (C.Y if bails < 3 else C.R)
    gain_s    = f"{'+' if gain_est >= 0 else ''}${gain_est:.2f}"
    gain_col  = C.G if gain_est > 0 else (C.X if gain_est == 0 else C.R)
    _bl(f"   Órdenes   {o_col}{o_ok:>3} ok  {o_err} err{C.X}   Bail-outs: {bail_col}{bails}{C.X}")
    _bl(f"   Redeems   {r_col}{r_ok:>3} ok  {r_err} err{C.X}   Ganancia:  {gain_col}{gain_s}{C.X}")

    # ── FILL RATE ───────────────────────────────────────────────────────────
    n_entered  = SESSION_STATS.get("markets_entered", 0)
    n_both     = SESSION_STATS.get("pairs_both_filled", 0)
    n_one      = SESSION_STATS.get("pairs_one_filled", 0)
    n_resolved = n_both + n_one + bails
    fill_real  = n_both / n_resolved if n_resolved > 0 else None
    fill_model = float(os.getenv("PLACE_45_P_BOTH_FILL_MODEL", "0.82"))
    if n_entered > 0:
        _sect("Fill Rate")
        _bl(f"   Entrados: {n_entered}   {C.G}✓ Ambos: {n_both}{C.X}   {C.Y}½ Single: {n_one}{C.X}   {C.R}✗ Bail: {bails}{C.X}")
        if fill_real is not None:
            fill_col = (C.G if fill_real >= fill_model * 0.85
                        else C.Y if fill_real >= fill_model * 0.60
                        else C.R)
            delta   = fill_real - fill_model
            delta_s = f"{'+' if delta >= 0 else ''}{delta:.1%}"
            _bl(f"   Fill real: {fill_col}{fill_real:.1%}{C.X}   Modelo: {fill_model:.0%}   Δ{delta_s}")
        else:
            _bl(f"   Fill real: —   (sin mercados cerrados aún)")
        log.debug("[FILL_SUMMARY] entered=%d both=%d one=%d bail=%d fill_real=%s",
                  n_entered, n_both, n_one, bails,
                  f"{fill_real:.3f}" if fill_real is not None else "N/A")

    # ── POSICIONES ABIERTAS ─────────────────────────────────────────────────
    if merged:
        _sect("Posiciones abiertas")
        _bl(f"   {C.B}{'Mercado':<18}  {'Shares':>6}  {'Valor':>8}{C.X}")
        _bl(f"   {'─' * 18}  {'─' * 6}  {'─' * 8}")
        for m in merged[:8]:
            slot = _short_market_title(m["title"])
            _bl(f"   {C.Y}{slot:<18}{C.X}  {m['shares']:>6.0f}  ${m['value']:>7.2f}")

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
    global WALLET_ADDRESS, redeem_r_requested, BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN, USABLE_BUDGET, MIN_WALLET_RESERVE, _redeem_lock
    _redeem_lock = asyncio.Lock()
    # --- Preparar dashboard (el Live context se abre justo antes del loop) ---
    if DASHBOARD_ENABLED:
        _dashboard.set_status("INICIANDO")
        # Sustituir console StreamHandler por DashboardLogHandler
        for h in list(log.handlers):
            if isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler):
                log.removeHandler(h)
        log.addHandler(DashboardLogHandler(_dashboard))
    else:
        log.info("Log file: %s", LOG_FILE)
    log.info("Initializing SDK...")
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
                log.info(" USDC.e balance (MetaMask): $%.2f", usdc_bal)
    except Exception:
        pass

    # Aplicar Kelly sizing si está habilitado y tenemos balance MetaMask
    if KELLY_ENABLED and usdc_bal > 0:
        BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN = apply_kelly_sizing(usdc_bal)
        USABLE_BUDGET = BUDGET_PER_MARKET * MAX_MARKETS_EXPOSURE
    elif KELLY_ENABLED:
        log.warning(" Kelly habilitado pero no se pudo leer balance MetaMask — usando config estática.")

    log.info("SDK ready. Total: $%.0f | Usable: $%.1f | Per market: $%.1f | UP: %d DN: %d @ %.2f",
             TOTAL_BUDGET, USABLE_BUDGET, BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN, PRICE)
    log.info("Auto-redeem: %s", "on (relayer gasless)" if relayer else "off")
    if relayer:
        log.info("Redeem cada %s s | Ciclo: %s s | Resumen cada %d ciclos", REDEEM_INTERVAL if REDEEM_INTERVAL else f"ciclo (~{LOOP_INTERVAL_SECONDS})", LOOP_INTERVAL_SECONDS, SESSION_SUMMARY_EVERY_N_CYCLES)
    log.info("")
    _start_redeem_r_listener()
    if sys.stdin.isatty():
        log.info("Consola: pulsa **r** para Redeem all.")
    if not os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "").strip():
        log.info("Alertas Telegram: no se enviarán (configura TELEGRAM_ALLOWED_CHAT_IDS y ejecuta telegram_bot.py).")
    global _session_start_bal
    clob_bal: float = 0.0
    clob_bal, clob_allow = await get_collateral_balance_allowance(client)
    if clob_bal >= 0 and clob_allow >= 0:
        _session_start_bal = clob_bal  # referencia para stop-loss de sesión
        log.info("Balance for orders (CLOB): $%.2f | Allowance: $%.2f", clob_bal, clob_allow)
        # --- AUTO MIN_WALLET_RESERVE basado en Kelly + CLOB balance ---
        if KELLY_ENABLED and clob_bal > 0:
            kelly_reserve_pct = max(0.0, 1.0 - KELLY_FRACTION * MAX_MARKETS_EXPOSURE)
            MIN_WALLET_RESERVE = max(5.0, round(clob_bal * kelly_reserve_pct, 2))
            log.info(
                " Kelly reserve auto: MIN_WALLET_RESERVE=$%.2f"
                " (%.0f%% de CLOB $%.2f ← 100%% − %.0f%% Kelly × %d mercados)",
                MIN_WALLET_RESERVE, kelly_reserve_pct * 100, clob_bal,
                KELLY_FRACTION * 100, MAX_MARKETS_EXPOSURE,
            )
        # Actualizar dashboard con balances iniciales
        _dashboard.update_wallet(usdc=usdc_bal, clob=clob_bal,
                                 kelly=BUDGET_PER_MARKET, reserve=MIN_WALLET_RESERVE)
        _dashboard.update_exposure(0, MAX_MARKETS_EXPOSURE)
        _dashboard.set_status("ACTIVO")
        min_bal, min_allow = 5.0, 5.0
        recommended = BUDGET_PER_MARKET
        _auto_approve_enabled = os.getenv("PLACE_45_AUTO_APPROVE", "false").strip().lower() in ("true", "1", "yes")
        if clob_allow == 0.0 and _auto_approve_enabled:
            log.warning("%s[AUTO-APPROVE] Allowance=0, intentando auto-aprobación on-chain...%s", C.Y, C.X)
            try:
                from src.utils.auto_approve import ensure_allowances
                _pk = _get_private_key()
                _ok = await ensure_allowances(_pk, log)
                if _ok:
                    clob_bal, clob_allow = await get_collateral_balance_allowance(client, force=True)
                    log.info("%s[AUTO-APPROVE] ✓ Allowance ahora $%.2f — listo para operar%s", C.G, clob_allow, C.X)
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
            log.error("%s  → PLACE_45_AUTO_APPROVE=true en .env  (o python scripts/approve_allowance.py)%s", C.R, C.X)
        elif clob_bal < min_bal or clob_allow < min_allow:
            log.warning("Minimum to place orders: $%.0f balance + $%.0f allowance (recommended $%.0f+). Your wallet may be insufficient.",
                        min_bal, min_allow, recommended)
            log.warning("Deposit USDC.e at polymarket.com (Balance -> Deposit). Polymarket uses USDC.e, not native USDC.")
            log.warning("(Positions on the web show position value, not balance available to trade.)")
        else:
            log.info("Minimum: $5 balance + $5 allowance (recommended $%.0f+ for this bot). Wallet OK.", recommended)
    # Verificar allowance CTF on-chain (necesario para SELL / bail-out). Si no, ventas fallan.
    if wallet_address:
        _ctf_ok = check_ctf_allowance(wallet_address)
        if _ctf_ok:
            log.info("%sCTF allowance OK (sell/bail-out habilitado).%s", C.G, C.X)
        else:
            log.warning("%s⚠ CTF allowance NO configurado — bail-out/SELL fallarán con 'not enough allowance'.%s", C.Y, C.X)
            log.warning("%s  Solución: python scripts/approve_allowance.py%s", C.Y, C.X)
    log.debug("[START] TOTAL_BUDGET=%s RESERVE=%s USABLE=%s PER_MARKET=%s PRICE=%s",
              TOTAL_BUDGET, RESERVE_PCT, USABLE_BUDGET, BUDGET_PER_MARKET, PRICE)

    ws_feed = WSBookFeed()
    btc_feed = WSBtcPriceFeed()
    placed_markets = set()
    past_markets = {}
    loop_count = 0
    _btc_task: asyncio.Task | None = None

    # Iniciar feed BTC en background (no bloquea si RTDS no conecta)
    _btc_task = asyncio.create_task(btc_feed.start())

    async def _cleanup_feeds() -> None:
        """Cancelar tasks de WS al salir del bot."""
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

    # -----------------------------------------------------------------------
    # market_resolved callback: marca el mercado como cerrado y encola redeem
    # inmediato (evita esperar REDEEM_INTERVAL segundos).
    # El WS envía condition_id (market) y winning_asset_id.
    # -----------------------------------------------------------------------
    _redeem_now_flag: list[bool] = [False]  # mutable para closure

    def _on_market_resolved(condition_id: str, winning_asset_id: str) -> None:
        log.info(
            " [WS] market_resolved recibido: condition=%s winner=%s — redeem inmediato",
            condition_id[:16], winning_asset_id[:16] if winning_asset_id else "?",
        )
        # Marcar todos los past_markets cuyo condition_id coincida
        for ts_key, info in past_markets.items():
            mkt_cid = info.get("condition_id", "")
            up_tok = info.get("up_token", "")
            dn_tok = info.get("dn_token", "")
            # Identificar por condition_id directo o porque el winning_asset_id
            # es uno de nuestros tokens
            if (
                (mkt_cid and mkt_cid == condition_id)
                or winning_asset_id in (up_tok, dn_tok)
            ):
                if not info.get("closed"):
                    info["closed"] = True
                    log.info(" [WS] Mercado ts=%d marcado como cerrado vía market_resolved", ts_key)
        _redeem_now_flag[0] = True

    ws_feed.on_market_resolved = _on_market_resolved

    now = int(time.time())
    log.info("Scanning recent markets for redemption...")
    # Recopilar todos los timestamps a escanear
    _scan_ts_list: list[int] = []
    _s = REF_15M
    while _s < now - 7200:
        _s += 900
    while _s < now:
        _scan_ts_list.append(_s)
        _s += 900
    # Lanzar todas las llamadas a get_market_info EN PARALELO (antes: N×200ms secuencial)
    async def _safe_mkt(slug: str) -> dict | None:
        try:
            return await get_market_info(slug)
        except Exception:
            return None
    _scan_slugs   = [f"btc-updown-15m-{t}" for t in _scan_ts_list]
    _scan_results = await asyncio.gather(*[_safe_mkt(s) for s in _scan_slugs])
    for _scan_t, _scan_m in zip(_scan_ts_list, _scan_results):
        if _scan_m is not None:
            past_markets[_scan_t] = {
                "redeemed": False,
                "up_token":    _scan_m["up_token"],
                "dn_token":    _scan_m["dn_token"],
                "condition_id": _scan_m.get("conditionId", ""),
            }
            placed_markets.add(_scan_t)
    log.info("Found %d market(s) to track (redemption).\n", len(past_markets))

    last_ws_prices = {}
    last_redeem_ts = 0.0

    # Abrir Live display justo antes del loop
    _dash_live = _dashboard.live_context()
    _dash_live.__enter__()

    while True:
        if os.path.exists(PAUSE_FILE):
            log.info(" Pausado (Telegram). Reanudar desde Bots.")
            await asyncio.sleep(10)
            continue
        now = int(time.time())
        now_f = time.time()

        # Limpiar diccionarios al inicio del ciclo con el `now` fresco
        _cutoff_now = now - 7200
        past_markets = {ts: v for ts, v in past_markets.items() if ts > _cutoff_now}
        placed_markets = {ts for ts in placed_markets if ts > _cutoff_now}
        last_ws_prices = {ts: v for ts, v in last_ws_prices.items() if ts > _cutoff_now}

        timestamps = next_market_timestamps(now)

        for ts in timestamps:
            if ts in placed_markets:
                continue

            slug = f"btc-updown-15m-{ts}"

            try:
                mkt = await get_market_info(slug)
            except Exception as e:
                _stat_error({"type": "get_market", "slug": slug[:30], "error": str(e)[:100]})
                log.debug("Market %s not available yet: %s", slug, e)
                continue

            secs_until = ts - now

            log.debug("=" * 55)
            log.debug(" MARKET: %s | Starts in: %ds", mkt.get("title", slug)[:50], max(0, secs_until))

            if not ws_feed.is_connected:
                await ws_feed.start([mkt["up_token"], mkt["dn_token"]])
            else:
                await ws_feed.subscribe([mkt["up_token"], mkt["dn_token"]])

            # Precios WS → dashboard (silencia log si dashboard activo)
            up_ask = ws_feed.get_best_ask(mkt["up_token"])
            dn_ask = ws_feed.get_best_ask(mkt["dn_token"])
            # Extraer hora del título (ej. "1:45PM-2:00PM ET")
            _time_match = _re_mod.search(r"\d{1,2}:\d{2}[AP]M[-–]\d{1,2}:\d{2}[AP]M", mkt.get("title", ""))
            _market_label = _time_match.group(0) if _time_match else mkt.get("title", slug)[:25]
            _dashboard.update_market(ts, up_ask=up_ask, dn_ask=dn_ask,
                                     label=_market_label, starts_in=max(0, secs_until))
            if up_ask is not None or dn_ask is not None:
                log.debug(" [%d] WS prices: UP ask=%.2f | DN ask=%.2f", ts, up_ask or 0, dn_ask or 0)

            # Paralelizar balance UP+DN (ahorra ~300-500ms)
            up_bal, dn_bal = await asyncio.gather(
                check_token_balance(client, mkt["up_token"]),
                check_token_balance(client, mkt["dn_token"]),
            )
            if up_bal > 0 or dn_bal > 0:
                log.info(" Already have position (UP=%.1f, DN=%.1f) — skipping", up_bal, dn_bal)
                placed_markets.add(ts)
                past_markets[ts] = {
                    "redeemed": False,
                    "up_token": mkt["up_token"], "dn_token": mkt["dn_token"],
                    "title": mkt.get("title", ""),
                    "condition_id": mkt.get("conditionId", ""),
                    "up_bal": up_bal, "dn_bal": dn_bal,
                }
                log.info("=" * 55)
                continue

            # Reintento 1 vez en fallo de red para no saltar mercado por un Request exception puntual
            live_orders = []
            clob_bal = -1.0
            for _check_attempt in range(2):
                try:
                    _orders_res, (clob_bal, _) = await asyncio.gather(
                        asyncio.to_thread(client.get_orders),
                        get_collateral_balance_allowance(client),
                    )
                    live_orders = _orders_res if isinstance(_orders_res, list) else []
                    break
                except Exception as _e:
                    err_s = str(_e).lower()
                    if _check_attempt == 0 and ("request" in err_s or "timeout" in err_s or "connection" in err_s):
                        log.debug(" Checks órdenes/balance falló (intento 1): %s — reintento en 0.5s", type(_e).__name__)
                        await asyncio.sleep(0.5)
                        continue
                    log.debug(" Error en checks de órdenes/balance: %s", _e)
                    break
            try:
                market_tokens = {mkt["up_token"], mkt["dn_token"]}
                existing = [o for o in live_orders
                            if o.get("status") == "LIVE"
                            and o.get("asset_id") in market_tokens]
                if existing:
                    log.debug(" This market already has %d order(s) on book — skipping", len(existing))
                    placed_markets.add(ts)
                    past_markets[ts] = {
                        "redeemed": False,
                        "up_token": mkt["up_token"], "dn_token": mkt["dn_token"],
                        "title": mkt.get("title", ""),
                        "condition_id": mkt.get("conditionId", ""),
                        "up_bal": -1, "dn_bal": -1,
                    }
                    continue
                # Límite exposición: no abrir más mercados si ya hay MAX con órdenes vivas
                live_asset_ids = {o["asset_id"] for o in live_orders
                                 if o.get("status") == "LIVE" and o.get("asset_id")}
                markets_with_orders = len(live_asset_ids) // 2  # 2 tokens por mercado
                if markets_with_orders >= MAX_MARKETS_EXPOSURE:
                    log.debug(" Exposure limit (%d markets) — skipping", MAX_MARKETS_EXPOSURE)
                    continue
                if clob_bal >= 0:
                    _update_kelly_from_balance(clob_bal)
                _cash_needed = BUDGET_PER_MARKET + 5.0
                if clob_bal >= 0 and clob_bal < _cash_needed:
                    log.debug(
                        " Cash insuficiente: $%.2f < $%.2f (budget $%.2f + buffer $5) — skipping",
                        clob_bal, _cash_needed, BUDGET_PER_MARKET,
                    )
                    continue
            except Exception as _e:
                log.debug(" Error en checks de órdenes/balance: %s", _e)

            # --- Depth check: liquidez asimétrica → riesgo ejecución no-atómica ---
            up_depth = _ask_depth_at(ws_feed, mkt["up_token"], PRICE)
            dn_depth = _ask_depth_at(ws_feed, mkt["dn_token"], PRICE)
            if up_depth >= 0 and dn_depth >= 0:
                log.info(" Book depth @≤%.2f: UP=%.1f DN=%.1f shares (need %d)",
                         PRICE, up_depth, dn_depth, SHARES_UP)
                ONE_SIDED_THRESHOLD = max(SHARES_UP, SHARES_DOWN) * 0.3  # era 0.5 — más permisivo
                if (up_depth >= ONE_SIDED_THRESHOLD and dn_depth < 1.0) or \
                   (dn_depth >= ONE_SIDED_THRESHOLD and up_depth < 1.0):
                    log.warning(" Depth asimétrica — un lado llenaría inmediatamente, "
                                "el otro sin liquidez. Saltando ciclo para evitar posición one-sided.")
                    log.info("=" * 55)
                    continue
            else:
                log.debug(" WS book sin datos — omitiendo depth check (órdenes maker normales)")

            # --- Pre-fetch fee para ambas patas (evita fallo/timeout en una sola pata) ---
            fee_up, fee_dn = await asyncio.gather(
                asyncio.to_thread(get_fee_rate_bps, mkt["up_token"], client),
                asyncio.to_thread(get_fee_rate_bps, mkt["dn_token"], client),
            )
            # --- Colocar UP y DOWN en PARALELO (reduce riesgo ejecución no-atómica) ---
            up_id, dn_id = await asyncio.gather(
                place_order(client, mkt["up_token"], "UP ", SHARES_UP, PRICE, fee_bps=fee_up),
                place_order(client, mkt["dn_token"], "DOWN", SHARES_DOWN, PRICE, fee_bps=fee_dn),
            )

            placed = (1 if up_id else 0) + (1 if dn_id else 0)
            log.info(" Done: %d order(s) placed (paralelo). Max cost this market: $%.2f", placed, BUDGET_PER_MARKET)

            if placed == 1:
                failed_token = mkt["dn_token"] if up_id else mkt["up_token"]
                failed_label = "DOWN" if up_id else "UP "
                failed_shares = SHARES_DOWN if up_id else SHARES_UP
                success_token = mkt["up_token"] if up_id else mkt["dn_token"]
                await asyncio.sleep(0.35)
                failed_fee_bps = get_fee_rate_bps(failed_token, client)
                retry_id = await place_order(client, failed_token, failed_label, failed_shares, PRICE, fee_bps=failed_fee_bps)
                if retry_id:
                    placed = 2
                    log.info(" [ONE-SIDE] Retry OK — segunda orden colocada.")
                else:
                    await cancel_market_orders(client, {success_token})
                    log.warning(" [ONE-SIDE] Retry fallido — orden única cancelada para evitar one-sided.")
                    continue
            elif placed == 0:
                log.debug(" Ambas órdenes fallaron — siguiente ciclo reintenta.")
                continue

            if placed > 0:
                SESSION_STATS["markets_entered"] += 1
            if placed == 2:
                log.debug("[MARKET_ENTERED] ts=%d ambas órdenes en el book", ts)

            placed_markets.add(ts)
            _btc_open = btc_feed.best_price()
            past_markets[ts] = {
                "redeemed": False,
                "up_token": mkt["up_token"],
                "dn_token": mkt["dn_token"],
                "title": mkt.get("title", ""),
                "condition_id": mkt.get("conditionId", ""),
                "btc_open_price": _btc_open,   # precio BTC al abrir (señal adelantada)
                "up_bal": -1,   # -1 = no cacheado aún
                "dn_bal": -1,
            }
            if _btc_open:
                log.info(" [BTC-FEED] Precio apertura BTC: $%.2f (umbral bail: %.1f%%)",
                         _btc_open, BAIL_BTC_PCT)

        try:
            await check_bail_out(client, ws_feed, past_markets, btc_feed=btc_feed)
        except Exception as _bail_err:
            log.debug("[check_bail_out] error: %s", _bail_err)
            _stat_error({"type": "check_bail_out", "error": str(_bail_err)[:150]})

        if redeem_r_requested:
            redeem_r_requested = False
            log.info("Redeem all (tecla r)...")
            await try_redeem_all(client, relayer, past_markets)
            last_redeem_ts = now_f
        elif _redeem_now_flag[0]:
            # market_resolved llegó por WS → redeem inmediato sin esperar intervalo
            _redeem_now_flag[0] = False
            log.info("Redeem inmediato (market_resolved via WS)...")
            await try_redeem_all(client, relayer, past_markets)
            last_redeem_ts = now_f
        elif not REDEEM_INTERVAL or (now_f - last_redeem_ts) >= REDEEM_INTERVAL:
            await try_redeem_all(client, relayer, past_markets)
            last_redeem_ts = now_f

        # --- Actualizar dashboard + precios WS ---
        live_markets_count = 0
        for ts, info in past_markets.items():
            if info.get("bailed") or info.get("redeemed"):
                continue
            up_ask = ws_feed.get_best_ask(info.get("up_token", ""))
            dn_ask = ws_feed.get_best_ask(info.get("dn_token", ""))
            has_pos = bool(info.get("up_bal", 0) or info.get("dn_bal", 0))
            _dashboard.update_market(ts, up_ask=up_ask, dn_ask=dn_ask, has_position=has_pos)
            if up_ask is not None or dn_ask is not None:
                last_ws_prices[ts] = (up_ask, dn_ask)
            live_markets_count += 1
        _dashboard.update_exposure(live_markets_count, MAX_MARKETS_EXPOSURE)

        loop_count += 1
        _dashboard.update_cycle(loop_count)
        if loop_count % 20 == 0:
            _cb = clob_bal if clob_bal is not None else 0.0  # type: ignore[name-defined]
            parts: list[str] = []
            for _ts_k, (_up_p, _dn_p) in sorted(last_ws_prices.items()):
                _raw_title = past_markets.get(_ts_k, {}).get("title", "")
                _lbl = _short_market_title(_raw_title) if _raw_title else (
                    lambda _dt: f"{_dt.hour%12 or 12}:{_dt.minute:02d}{'PM' if _dt.hour>=12 else 'AM'}"
                )(datetime.fromtimestamp(_ts_k))
                _u = f"{_up_p:.3f}" if _up_p else " -- "
                _d = f"{_dn_p:.3f}" if _dn_p else " -- "
                _sum = (_up_p or 0) + (_dn_p or 0)
                _sig = (f"  {C.G}<<<{C.X}" if _sum > 0 and _sum < 0.92
                        else f"  {C.Y}<{C.X}" if _sum > 0 and _sum < 0.97
                        else "")
                parts.append(
                    f"{C.B}{_lbl}{C.X}  UP {C.Y}{_u}{C.X}  DN {C.Y}{_d}{C.X}"
                    f"  S={_sum:.3f}{_sig}"
                )
            mkt_str = f"  {C.B}|{C.X}  ".join(parts) if parts else f"{C.B}(sin datos WS){C.X}"
            try:
                from src.bot.balance_log import get_roi as _get_roi
                _roi_c = _get_roi(_cb)
                _roi_str = (
                    f"  {C.G if _roi_c['pnl'] >= 0 else C.R}"
                    f"ROI {'+' if _roi_c['pnl'] >= 0 else ''}{_roi_c['roi_pct']:.2f}%{C.X}"
                ) if _roi_c else ""
            except Exception:
                _roi_str = ""
            log.info("%s#%d%s  %s  %sCLOB $%.2f%s%s",
                     C.B, loop_count, C.X, mkt_str, C.Y, _cb, C.X, _roi_str)
        if loop_count % SESSION_SUMMARY_EVERY_N_CYCLES == 0 and loop_count > 0:
            # fetch_positions y get_collateral en paralelo (ahorra ~300ms por summary)
            next_redeem_s = max(0, (REDEEM_INTERVAL or 0) - (now_f - last_redeem_ts))
            positions, (clob_now, _) = await asyncio.gather(
                fetch_positions(wallet_address),
                get_collateral_balance_allowance(client, force=True),
            )
            _log_session_summary(wallet_address, positions, loop_count, next_redeem_s)
            # Actualizar dashboard y variable local de balance CLOB + recalcular Kelly
            if clob_now >= 0:
                clob_bal = clob_now  # type: ignore[assignment]
                _update_kelly_from_balance(clob_bal)
                log.debug("[Kelly] Recalculado: budget=$%.2f UP=%d DN=%d reserve=$%.2f",
                          BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN, MIN_WALLET_RESERVE)
                # ── Stop-loss de sesión ──────────────────────────────────────────
                if SESSION_STOP_LOSS_PCT < 0 and _session_start_bal > 0:
                    _sl_pct = (clob_bal - _session_start_bal) / _session_start_bal * 100
                    if _sl_pct < SESSION_STOP_LOSS_PCT:
                        log.warning(
                            "%s[STOP-LOSS SESIÓN]%s Balance CLOB cayó %.1f%% desde inicio "
                            "($%.2f → $%.2f, umbral %.0f%%) — considera pausar el bot.",
                            C.R, C.X, abs(_sl_pct), _session_start_bal, clob_bal, SESSION_STOP_LOSS_PCT,
                        )
                        _alert(
                            f"🛑 [15m] STOP-LOSS SESIÓN: balance cayó {abs(_sl_pct):.1f}% "
                            f"(${_session_start_bal:.2f}→${clob_bal:.2f}, umbral {SESSION_STOP_LOSS_PCT:.0f}%)",
                            "error", "place_45",
                        )
                # ────────────────────────────────────────────────────────────────
            _dashboard.update_wallet(clob=clob_now if clob_now >= 0 else -1.0)
            _dashboard.update_stats(
                orders_placed=SESSION_STATS["orders_placed"],
                orders_failed=SESSION_STATS["orders_failed"],
                bails=SESSION_STATS.get("bail_outs", 0),
                redeems=SESSION_STATS.get("redemptions", 0),
                redeem_failed=SESSION_STATS.get("redeem_failed", 0),
                profit_est=SESSION_STATS.get("total_gain_estimate", 0.0)
                           - SESSION_STATS.get("total_cost_estimate", 0.0),
            )

        _dashboard.refresh()   # actualiza el dashboard al final de cada ciclo
        await asyncio.sleep(LOOP_INTERVAL_SECONDS)

    await _cleanup_feeds()


if __name__ == "__main__":
    _write_pid_file()
    atexit.register(_remove_pid_file)
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        log.info("Stopped by user.")
        _log_session_summary(WALLET_ADDRESS)
    except Exception as _e:
        log.exception("Error fatal: %s", _e)
        raise
    finally:
        try:
            _dashboard.live_context().__exit__(None, None, None)
        except Exception:
            pass
        _remove_pid_file()
