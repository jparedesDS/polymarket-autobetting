"""
Configuración común para place_45_5m y telegram_bot.
Carga .env una vez y expone paths y constantes compartidas.
No afecta a la velocidad ni frecuencia de llamadas a APIs (solo lectura al arranque).
"""

import os
from pathlib import Path

# Raíz del repo (este archivo está en src/config.py)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = str(_PROJECT_ROOT)
LOG_DIR = _PROJECT_ROOT / "logs"
DATA_DIR = _PROJECT_ROOT / "data"

# Cargar .env una sola vez al importar el módulo
from dotenv import load_dotenv
load_dotenv(Path(PROJECT_ROOT) / ".env")


def _env(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


def _env_float(key: str, default: float = 0.0) -> float:
    try:
        v = _env(key)
        return float(v) if v else default
    except ValueError:
        return default


def _env_int(key: str, default: int = 0) -> int:
    try:
        v = _env(key)
        return int(float(v)) if v else default
    except ValueError:
        return default


def _env_bool(key: str, default: bool = False) -> bool:
    return _env(key).lower() in ("true", "1", "yes") if os.getenv(key) else default


# --- place_45_5m: todas las constantes (una sola lectura al importar) ---
def _env_float_5m(key_5m: str, key_15m: str, default: float) -> float:
    v = _env_float(key_5m)
    if v != 0.0:
        return v
    return _env_float(key_15m, default)

# Presupuesto y mercados: 0 = Kelly (respeta backtest/Monte Carlo); >0 = apuesta fija por mercado (ej. 12)
PLACE_45_5M_MAX_BUDGET_PER_MARKET = _env_float("PLACE_45_5M_MAX_BUDGET_PER_MARKET", 0.0)
# Máximo de mercados 5m con posición a la vez. 2 = 4 apuestas (UP+DN por mercado). Reduce exposición y cola de redeems.
PLACE_45_5M_MAX_MARKETS = max(1, _env_int("PLACE_45_5M_MAX_MARKETS", 2))
# Shares por lado (UP y DN). Si >0 fija apuesta: 15 → 15+15 @ 0.45 = $13.50/mercado; 0 = derivar de budget/Kelly
PLACE_45_5M_SHARES_PER_SIDE = max(0, _env_int("PLACE_45_5M_SHARES_PER_SIDE", 15))

# Kelly: modo conservador = fraction más bajo (0.08). Budget = balance × fraction; Monte Carlo usa P_BOTH_FILL y BAIL.
PLACE_45_5M_KELLY_ENABLED = _env_bool("PLACE_45_5M_KELLY_ENABLED", True)
PLACE_45_5M_KELLY_FRACTION = max(0.01, min(0.50, _env_float("PLACE_45_5M_KELLY_FRACTION", 0.08)))

# Bail y fill
PLACE_45_5M_BAIL_PRICE = max(0.51, min(0.95, _env_float_5m("PLACE_45_5M_BAIL_PRICE", "PLACE_45_BAIL_PRICE", 0.68)))
PLACE_45_5M_TAKER_FEE_AT_BAIL = max(0.0, min(0.05, _env_float("PLACE_45_5M_TAKER_FEE_AT_BAIL", 0.011)))
PLACE_45_5M_BAIL_BTC_PCT = _env_float_5m("PLACE_45_5M_BAIL_BTC_PCT", "PLACE_45_BAIL_BTC_PCT", 0.35)
# Probabilidad modelo de que llenen ambas patas (UP+DN). Modo conservador: 0.65. Kelly y Monte Carlo usan este valor.
PLACE_45_5M_P_BOTH_FILL_MODEL = max(0.01, min(0.99, _env_float("PLACE_45_5M_P_BOTH_FILL_MODEL", 0.65)))
PLACE_45_5M_SESSION_STOP_LOSS_PCT = _env_float("PLACE_45_5M_SESSION_STOP_LOSS_PCT", 0.0)
PLACE_45_5M_MIN_BAIL_BID = max(0.0, _env_float_5m("PLACE_45_5M_MIN_BAIL_BID", "PLACE_45_MIN_BAIL_BID", 0.04))
# One-leg take-profit: vender one-leg si bid >= este valor (ej. 0.46 = ~2% profit). 0 = desactivado.
PLACE_45_5M_ONE_LEG_PROFIT_MIN_BID = max(0.0, min(0.99, _env_float("PLACE_45_5M_ONE_LEG_PROFIT_MIN_BID", 0.46)))
# Segundos desde entrada antes de considerar one-leg profit (evita falsos positivos: UP llenó, DN aún en orden LIVE).
PLACE_45_5M_ONE_LEG_MIN_AGE_SECONDS = max(0, min(300, _env_int("PLACE_45_5M_ONE_LEG_MIN_AGE_SECONDS", 60)))

# Ventana de mercados 5m a rastrear (segundos hacia atrás). 7200 = 2h = 24 mercados = 48 tokens WS.
# Reducir (ej. 3600 = 1h → 24 tokens) si quieres menos suscripciones WS; asegura poder redeem posiciones antiguas.
PLACE_45_5M_PAST_MARKETS_WINDOW_SECONDS = max(300, min(86400, _env_int("PLACE_45_5M_PAST_MARKETS_WINDOW_SECONDS", 7200)))
# Redeem e intervalos (velocidad/APIs: mismos valores que antes, solo centralizados)
PLACE_45_5M_MAX_REDEEMS_PER_RUN = max(0, _env_int("PLACE_45_5M_MAX_REDEEMS_PER_RUN", 5))
_relay_delay = _env_float("PLACE_45_5M_RELAYER_DELAY_BETWEEN_REDEEMS", -1.0)
if _relay_delay < 0:
    _relay_delay = _env_float("RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS", 3.0)
PLACE_45_5M_RELAYER_DELAY = max(0.0, _relay_delay)
PLACE_45_5M_REDEEM_INTERVAL_SECONDS = max(0, _env_int("PLACE_45_5M_REDEEM_INTERVAL_SECONDS", 60))
PLACE_45_5M_LOOP_INTERVAL_SECONDS = max(0.25, _env_float("PLACE_45_5M_LOOP_INTERVAL_SECONDS", 3.0))
# Intervalo extra de chequeo bail (s). >0 = segundo check N s después del primero → vende más rápido. 0 = solo un check por ciclo.
PLACE_45_5M_BAIL_CHECK_INTERVAL_SECONDS = max(0.0, min(2.5, _env_float("PLACE_45_5M_BAIL_CHECK_INTERVAL_SECONDS", 1.0)))
# Delay entre colocar UP y DOWN (segundos). >0 = secuencial para reducir single-leg; 0 = paralelo (como antes).
PLACE_45_5M_ORDER_SIDES_DELAY_SECONDS = max(0.0, _env_float("PLACE_45_5M_ORDER_SIDES_DELAY_SECONDS", 2.0))
# Ventana de entrada (s): intentar colocar cuando "Starts in" <= este valor. 300 = inmediato (hasta 5 min antes; entra en cuanto el mercado está en escaneo).
PLACE_45_5M_ENTRY_WINDOW_SECONDS = max(60, min(600, _env_int("PLACE_45_5M_ENTRY_WINDOW_SECONDS", 300)))
# Si True, no intentar entrar en el primer slot de la lista (el que ya está en curso). Solo entrar en el siguiente y posteriores.
PLACE_45_5M_SKIP_FIRST_MARKET = _env_bool("PLACE_45_5M_SKIP_FIRST_MARKET", True)
# Filtro volatilidad CEX (Polymarket Bitcoin 5m): no entrar si BTC se movió más de este % en la ventana. 0 = desactivado.
PLACE_45_5M_VOLATILITY_FILTER_PCT = max(0.0, min(5.0, _env_float("PLACE_45_5M_VOLATILITY_FILTER_PCT", 0.5)))
PLACE_45_5M_VOLATILITY_WINDOW_SECONDS = max(30, min(300, _env_int("PLACE_45_5M_VOLATILITY_WINDOW_SECONDS", 120)))
PLACE_45_5M_REDEEM_STATUS_POLL_INTERVAL = max(1.0, min(10.0, _env_float("PLACE_45_5M_REDEEM_STATUS_POLL_INTERVAL", 2.0)))
PLACE_45_5M_GAMMA_HTTP_TIMEOUT = max(5, min(30, _env_int("PLACE_45_5M_GAMMA_HTTP_TIMEOUT", 10)))

# On-chain fallback
PLACE_45_5M_AUTO_ONCHAIN_ON_429 = _env_bool("PLACE_45_5M_AUTO_ONCHAIN_ON_429", True)
PLACE_45_5M_REDEEM_ONCHAIN_COOLDOWN_SECONDS = max(0, _env_int("PLACE_45_5M_REDEEM_ONCHAIN_COOLDOWN_SECONDS", 43200))
PLACE_45_5M_REDEEM_FAILURES_BEFORE_ONCHAIN = max(0, _env_int("PLACE_45_5M_REDEEM_FAILURES_BEFORE_ONCHAIN", 1))
# Si la tx del relayer lleva más de N s pendiente, intentar on-chain para ese mercado (no dejar dinero colgado)
PLACE_45_5M_RELAYER_PENDING_TIMEOUT_SECONDS = max(60, _env_int("PLACE_45_5M_RELAYER_PENDING_TIMEOUT_SECONDS", 120))

# Barrido on-chain cada hora (Data API redeemable → on-chain). En punto (minuto 0) por defecto.
PLACE_45_5M_HOURLY_ONCHAIN_SWEEP = _env_bool("PLACE_45_5M_HOURLY_ONCHAIN_SWEEP", True)
PLACE_45_5M_HOURLY_SWEEP_MINUTE = max(0, min(59, _env_int("PLACE_45_5M_HOURLY_SWEEP_MINUTE", 0)))

# Reserva y auto-approve
PLACE_45_5M_MIN_WALLET_RESERVE = max(1.0, min(1000.0, _env_float("PLACE_45_5M_MIN_WALLET_RESERVE", 10.0)))
# Margen mínimo (USD) sobre BUDGET_PER_MARKET para permitir una entrada: (clob_bal - reserva) >= BUDGET_PER_MARKET + esto.
PLACE_45_5M_MIN_CASH_BUFFER = max(0.0, min(50.0, _env_float("PLACE_45_5M_MIN_CASH_BUFFER", 5.0)))
PLACE_45_5M_AUTO_APPROVE = _env_bool("PLACE_45_5M_AUTO_APPROVE", True)
# Intervalo (segundos) para ejecutar approve_allowance automáticamente (USDC + CTF). 0 = desactivado. Ej: 3600 = cada hora.
PLACE_45_5M_APPROVAL_CHECK_INTERVAL_SECONDS = max(0, _env_int("PLACE_45_5M_APPROVAL_CHECK_INTERVAL_SECONDS", 3600))
# Desviación por fee: reducir limit price en este % para que coste efectivo (post-fee) ≈ PRICE. 0 = desactivado. Ej: 0.015 = 1.5%.
PLACE_45_5M_FEE_ADJUST_PCT = max(0.0, min(0.05, _env_float("PLACE_45_5M_FEE_ADJUST_PCT", 0.0)))
# Filtro volatilidad BTC (Polymarket Bitcoin 5m): no entrar si BTC se movió >X% en los últimos N s. 0 = desactivado.
PLACE_45_5M_VOLATILITY_FILTER_PCT = max(0.0, min(5.0, _env_float("PLACE_45_5M_VOLATILITY_FILTER_PCT", 0.5)))
PLACE_45_5M_VOLATILITY_WINDOW_SECONDS = max(30, min(300, _env_int("PLACE_45_5M_VOLATILITY_WINDOW_SECONDS", 120)))

# --- place_45 (15m): modo conservador Kelly + Monte Carlo (fill 0.65), mismas claves que 5m ---
PLACE_45_MAX_BUDGET_PER_MARKET = _env_float("PLACE_45_MAX_BUDGET_PER_MARKET", 0.0)
PLACE_45_MAX_MARKETS = max(1, _env_int("PLACE_45_MAX_MARKETS", 2))
PLACE_45_KELLY_ENABLED = _env_bool("PLACE_45_KELLY_ENABLED", True)
PLACE_45_KELLY_FRACTION = max(0.01, min(0.50, _env_float("PLACE_45_KELLY_FRACTION", 0.10)))
PLACE_45_BAIL_PRICE = max(0.51, min(0.95, _env_float("PLACE_45_BAIL_PRICE", 0.68)))
PLACE_45_TAKER_FEE_AT_BAIL = max(0.0, min(0.05, _env_float("PLACE_45_TAKER_FEE_AT_BAIL", 0.011)))
PLACE_45_BAIL_BTC_PCT = _env_float("PLACE_45_BAIL_BTC_PCT", 0.30)
PLACE_45_P_BOTH_FILL_MODEL = max(0.01, min(0.99, _env_float("PLACE_45_P_BOTH_FILL_MODEL", 0.65)))
PLACE_45_SESSION_STOP_LOSS_PCT = _env_float("PLACE_45_SESSION_STOP_LOSS_PCT", 0.0)
PLACE_45_MIN_BAIL_BID = max(0.0, _env_float("PLACE_45_MIN_BAIL_BID", 0.04))

PLACE_45_MAX_REDEEMS_PER_RUN = max(0, _env_int("PLACE_45_MAX_REDEEMS_PER_RUN", 0))
_place45_relay = _env_float("PLACE_45_RELAYER_DELAY_BETWEEN_REDEEMS", -1.0)
if _place45_relay < 0:
    _place45_relay = _env_float("RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS", 3.0)
PLACE_45_RELAYER_DELAY = max(0.0, _place45_relay)
PLACE_45_REDEEM_INTERVAL_SECONDS = max(0, _env_int("PLACE_45_REDEEM_INTERVAL_SECONDS", 60))
PLACE_45_LOOP_INTERVAL_SECONDS = max(0.25, _env_float("PLACE_45_LOOP_INTERVAL_SECONDS", 0.25))
PLACE_45_REDEEM_STATUS_POLL_INTERVAL = max(1.0, min(10.0, _env_float("PLACE_45_REDEEM_STATUS_POLL_INTERVAL", 2.0)))
PLACE_45_GAMMA_HTTP_TIMEOUT = max(5, min(30, _env_int("PLACE_45_GAMMA_HTTP_TIMEOUT", 10)))

PLACE_45_AUTO_ONCHAIN_ON_429 = _env_bool("PLACE_45_AUTO_ONCHAIN_ON_429", True)
PLACE_45_REDEEM_ONCHAIN_COOLDOWN_SECONDS = max(0, _env_int("PLACE_45_REDEEM_ONCHAIN_COOLDOWN_SECONDS", 3600))
PLACE_45_REDEEM_FAILURES_BEFORE_ONCHAIN = max(0, _env_int("PLACE_45_REDEEM_FAILURES_BEFORE_ONCHAIN", 3))
PLACE_45_MIN_WALLET_RESERVE = max(1.0, min(1000.0, _env_float("PLACE_45_MIN_WALLET_RESERVE", 50.0)))
# Desviación por fee (igual que 5m): limit price = PRICE * (1 - FEE_ADJUST_PCT). 0 = desactivado.
PLACE_45_FEE_ADJUST_PCT = max(0.0, min(0.05, _env_float("PLACE_45_FEE_ADJUST_PCT", 0.0)))

# --- Telegram ---
TELEGRAM_BOT_TOKEN = _env("TELEGRAM_BOT_TOKEN")
TELEGRAM_ALLOWED_CHAT_IDS = _env("TELEGRAM_ALLOWED_CHAT_IDS")

# --- Bot arbitraje (arb_bot.py). No modifica place_45_5m ni telegram_bot. ---
ARB_THRESHOLD = max(0.005, min(0.10, _env_float("ARB_THRESHOLD", 0.02)))
ARB_FEE_ESTIMATE = max(0.0, min(0.05, _env_float("ARB_FEE_ESTIMATE", 0.01)))
ARB_SCAN_INTERVAL_SECONDS = max(5, min(120, _env_int("ARB_SCAN_INTERVAL_SECONDS", 10)))
ARB_MAX_MARKETS_PER_SCAN = max(10, min(200, _env_int("ARB_MAX_MARKETS_PER_SCAN", 50)))
ARB_MAX_USD_PER_TRADE = max(1.0, min(1000.0, _env_float("ARB_MAX_USD_PER_TRADE", 50.0)))
ARB_MIN_USD_PER_TRADE = max(1.0, min(100.0, _env_float("ARB_MIN_USD_PER_TRADE", 5.0)))
ARB_ENABLE_EXECUTION = _env_bool("ARB_ENABLE_EXECUTION", False)
ARB_GAMMA_HTTP_TIMEOUT = max(5, min(30, _env_int("ARB_GAMMA_HTTP_TIMEOUT", 15)))
ARB_CLOB_HTTP_TIMEOUT = max(5, min(30, _env_int("ARB_CLOB_HTTP_TIMEOUT", 10)))
# Segundos de validez para órdenes GTD (now + 60 + este valor; doc Polymarket).
ARB_ORDER_EXPIRATION_SECONDS = max(60, min(3600, _env_int("ARB_ORDER_EXPIRATION_SECONDS", 120)))
# Cooldown por mercado: no volver a ejecutar el mismo mercado antes de N segundos.
ARB_COOLDOWN_SECONDS = max(0, min(600, _env_int("ARB_COOLDOWN_SECONDS", 60)))
# Solo registrar oportunidades "BUY BOTH" (sum < 1). Si false, también registra "SHORT PAR" (sum > 1).
ARB_ONLY_BUY_BOTH = _env_bool("ARB_ONLY_BUY_BOTH", False)
# Excluir mercados de Bitcoin/crypto (5m/15m up-down, etc.) del escaneo de arb_bot.
ARB_EXCLUDE_BITCOIN = _env_bool("ARB_EXCLUDE_BITCOIN", True)
