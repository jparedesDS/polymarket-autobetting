"""
Bot BTC 15m — estrategia late-maker (piloto).

Coloca UNA orden límite al lado ganador cerca del cierre (T-20s) a 90–95¢.
No modifica place_45_5m ni place_45. No está en run_all ni watchdog.

Activación: PLACE_LATE_15M_ENABLED=true en .env (por defecto false = no opera).
Uso: python scripts/place_late_15m.py
"""

import asyncio
import logging
import os
import sys
import time
from pathlib import Path

import httpx

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from src.bot.colores import C
from src.bot.fee_rate import get_fee_rate_bps, get_fee_rejection_hint
from src.bot.ws_btc_price_feed import WSBtcPriceFeed

from dotenv import load_dotenv
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

# --- Config (todos con prefijo PLACE_LATE_15M_) ---
ENABLED = os.getenv("PLACE_LATE_15M_ENABLED", "false").strip().lower() in ("true", "1", "yes")
REF_15M = 1771268400
WINDOW_S = 900
T_SECONDS_BEFORE_CLOSE = int(os.getenv("PLACE_LATE_15M_T_SECONDS", "20") or 20)  # T-20s
PRICE = float(os.getenv("PLACE_LATE_15M_PRICE", "0.92") or 0.92)  # 90–95¢
MAX_USD_PER_WINDOW = float(os.getenv("PLACE_LATE_15M_MAX_USD_PER_WINDOW", "30") or 30)
GAMMA_URL = "https://gamma-api.polymarket.com"
GAMMA_HTTP_TIMEOUT = 20
SLUG_PREFIX = "btc-updown-15m"

LOG_DIR = Path(PROJECT_ROOT) / "logs"
LOG_DIR.mkdir(exist_ok=True)
log = logging.getLogger("place_late_15m")
log.setLevel(logging.DEBUG)
log.handlers.clear()
ch = logging.StreamHandler()
ch.setLevel(logging.INFO)
ch.setFormatter(logging.Formatter(f"{C.B}%(asctime)s{C.X} %(message)s", datefmt="%H:%M:%S"))
log.addHandler(ch)
fh = logging.FileHandler(LOG_DIR / f"place_late_15m_{time.strftime('%Y%m%d')}.log", encoding="utf-8")
fh.setLevel(logging.DEBUG)
fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
log.addHandler(fh)

for _name in ("src.bot.ws_btc_price_feed",):
    _l = logging.getLogger(_name)
    _l.setLevel(logging.DEBUG)
    _l.handlers.clear()
    _l.addHandler(ch)
    _l.addHandler(fh)
    _l.propagate = False


def current_15m_window_start(now_ts: float) -> int:
    """Timestamp de inicio de la ventana 15m actual (alineado a REF_15M)."""
    return REF_15M + WINDOW_S * int((now_ts - REF_15M) // WINDOW_S)


async def get_market_info(slug: str) -> dict:
    """Datos del mercado desde Gamma API (up_token, dn_token, title)."""
    async with httpx.AsyncClient(timeout=GAMMA_HTTP_TIMEOUT) as c:
        r = await c.get(f"{GAMMA_URL}/events", params={"slug": slug})
        r.raise_for_status()
        data = r.json()
        if not data:
            raise ValueError(f"No event for {slug}")
        markets = data[0].get("markets") or []
        if not markets:
            raise ValueError(f"No markets for {slug}")
        m = markets[0]
        import json
        tokens = json.loads(m["clobTokenIds"]) if isinstance(m["clobTokenIds"], str) else m["clobTokenIds"]
        return {
            "up_token": tokens[0],
            "dn_token": tokens[1],
            "title": m.get("question", slug),
        }


def init_clob_client():
    from py_clob_client.client import ClobClient
    from py_clob_client.clob_types import ApiCreds
    pk = os.getenv("POLYMARKET_PRIVATE_KEY", "").strip()
    if not pk:
        raise SystemExit("POLYMARKET_PRIVATE_KEY no está en .env")
    if pk.startswith("0x"):
        pk = pk[2:]
    client = ClobClient("https://clob.polymarket.com", chain_id=137, key=pk, signature_type=0)
    api_key = os.getenv("POLYMARKET_API_KEY", "")
    api_secret = os.getenv("POLYMARKET_API_SECRET", "")
    passphrase = os.getenv("POLYMARKET_PASSPHRASE", "")
    if api_key and api_secret and passphrase:
        client.set_api_creds(ApiCreds(api_key=api_key, api_secret=api_secret, api_passphrase=passphrase))
    else:
        client.set_api_creds(client.derive_api_key())
    return client


def place_late_order(client, token_id: str, side: str, shares: float) -> str | None:
    """Coloca una orden límite BUY a PRICE. Devuelve order_id o None."""
    from py_clob_client.order_builder.constants import BUY
    from py_clob_client.clob_types import OrderArgs, OrderType
    expiration = int(time.time()) + 300
    fee_bps = get_fee_rate_bps(token_id, client)
    order_args = OrderArgs(
        token_id=token_id,
        price=PRICE,
        size=round(shares, 1),
        side=BUY,
        expiration=expiration,
        fee_rate_bps=fee_bps,
    )
    try:
        signed = client.create_order(order_args)
        result = client.post_order(signed, OrderType.GTD)
        oid = result.get("orderID", result.get("id", ""))
        return oid if oid else None
    except Exception as e:
        err_msg = str(e)[:120]
        log.error(" [LATE 15m] Orden fallida %s — %s", side, err_msg)
        fee_hint = get_fee_rejection_hint(err_msg)
        if fee_hint:
            log.info("  → %s", fee_hint)
        return None


async def run_loop(client, btc_feed: WSBtcPriceFeed):
    open_prices: dict[int, float] = {}
    placed_windows: set[int] = set()
    while True:
        now = time.time()
        window_ts = current_15m_window_start(now)
        market_end = window_ts + WINDOW_S
        # Primer minuto de la ventana: guardar precio como "open"
        if now < window_ts + 60:
            p = btc_feed.best_price()
            if p is not None and window_ts not in open_prices:
                open_prices[window_ts] = p
                log.debug("[LATE 15m] open_price ts=%d -> %.2f", window_ts, p)
        # Limpiar opens viejos (solo mantener ventana actual y anterior)
        for k in list(open_prices.keys()):
            if k < window_ts - WINDOW_S:
                del open_prices[k]
        # Limpiar ventanas ya apostadas (más de 2 ventanas atrás)
        placed_windows -= {w for w in placed_windows if w < window_ts - WINDOW_S * 2}

        # Esperar hasta T-T_SECONDS_BEFORE_CLOSE
        fire_at = market_end - T_SECONDS_BEFORE_CLOSE
        if now < fire_at:
            wait_s = fire_at - now
            log.debug("[LATE 15m] esperando T-%ds (%.1fs)", T_SECONDS_BEFORE_CLOSE, wait_s)
            await asyncio.sleep(min(wait_s, 5.0))
            continue

        # Una sola orden por ventana
        if window_ts in placed_windows:
            await asyncio.sleep(5.0)
            continue
        if now > market_end + 10:
            await asyncio.sleep(5.0)
            continue

        open_price = open_prices.get(window_ts)
        current_price = btc_feed.best_price()
        if open_price is None or current_price is None:
            log.warning(" [LATE 15m] Sin open o current price — saltando ventana %d", window_ts)
            await asyncio.sleep(5.0)
            continue

        winning_up = current_price > open_price
        side = "UP" if winning_up else "DN"
        slug = f"{SLUG_PREFIX}-{window_ts}"
        try:
            mkt = await get_market_info(slug)
        except Exception as e:
            log.warning(" [LATE 15m] Gamma API %s — %s", slug, e)
            await asyncio.sleep(5.0)
            continue

        token_id = mkt["up_token"] if winning_up else mkt["dn_token"]
        shares = max(0.5, min(MAX_USD_PER_WINDOW / PRICE, 200.0))
        shares = round(shares, 1)

        placed_windows.add(window_ts)
        oid = await asyncio.to_thread(place_late_order, client, token_id, side, shares)
        if oid:
            log.info(" %s[LATE 15m]%s %s %.1f @ %.2f [%s] %s", C.G, C.X, side, shares, PRICE, oid[:12], slug)
        else:
            log.warning(" [LATE 15m] No se colocó orden %s %s", side, slug)

        # Dormir hasta siguiente ventana
        await asyncio.sleep(max(5.0, market_end - time.time() + 15))


async def main():
    if not ENABLED:
        log.info(" %s[LATE 15m]%s Script desactivado. PLACE_LATE_15M_ENABLED=true en .env para activar.", C.C, C.X)
        return
    log.info(" %s[LATE 15m]%s Piloto 15m late-maker | T-%ds @ %.2f | max $%.0f/ventana", C.G, C.X, T_SECONDS_BEFORE_CLOSE, PRICE, MAX_USD_PER_WINDOW)
    client = init_clob_client()
    btc_feed = WSBtcPriceFeed()
    await btc_feed.start()
    try:
        await run_loop(client, btc_feed)
    finally:
        await btc_feed.stop()


if __name__ == "__main__":
    asyncio.run(main())
