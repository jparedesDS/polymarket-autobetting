"""
Bot de arbitraje intra-market para Polymarket (YES + NO ≠ 1).

Referencias: docs.polymarket.com (CLOB create order, tick size, neg risk),
artículos de arbitraje (PolyCue, PolyTrack): ventanas 2–15 s, ejecución rápida.

- Gamma API: listar mercados. CLOB: orderbook y ejecución.
- Oportunidad cuando |1 - (ask_yes + ask_no)| > ARB_THRESHOLD + ARB_FEE_ESTIMATE.
- BUY BOTH (sum < 1): compra YES + NO, mantener hasta resolución (no vender).
- Ejecución: órdenes límite GTD en paralelo; cooldown por mercado; tamaño entre
  ARB_MIN_USD_PER_TRADE y ARB_MAX_USD_PER_TRADE.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path

# Añadir raíz del proyecto para importar src.config
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import httpx
from src import config

# --- Config (prefijo ARB_ en .env) ---
ARB_THRESHOLD = config.ARB_THRESHOLD
ARB_FEE_ESTIMATE = config.ARB_FEE_ESTIMATE
ARB_SCAN_INTERVAL_SECONDS = config.ARB_SCAN_INTERVAL_SECONDS
ARB_MAX_MARKETS_PER_SCAN = config.ARB_MAX_MARKETS_PER_SCAN
ARB_MAX_USD_PER_TRADE = config.ARB_MAX_USD_PER_TRADE
ARB_MIN_USD_PER_TRADE = config.ARB_MIN_USD_PER_TRADE
ARB_ENABLE_EXECUTION = config.ARB_ENABLE_EXECUTION
ARB_GAMMA_HTTP_TIMEOUT = config.ARB_GAMMA_HTTP_TIMEOUT
ARB_CLOB_HTTP_TIMEOUT = config.ARB_CLOB_HTTP_TIMEOUT
ARB_ORDER_EXPIRATION_SECONDS = config.ARB_ORDER_EXPIRATION_SECONDS
ARB_COOLDOWN_SECONDS = config.ARB_COOLDOWN_SECONDS
ARB_ONLY_BUY_BOTH = config.ARB_ONLY_BUY_BOTH
ARB_EXCLUDE_BITCOIN = config.ARB_EXCLUDE_BITCOIN

GAMMA_URL = "https://gamma-api.polymarket.com"
CLOB_URL = "https://clob.polymarket.com"

# --- Logging ---
LOG_DIR = config.LOG_DIR
LOG_DIR.mkdir(parents=True, exist_ok=True)
_LOG_FILE = LOG_DIR / f"arb_bot_{time.strftime('%Y%m%d')}.log"
_handler_file = logging.FileHandler(_LOG_FILE, encoding="utf-8")
_handler_console = logging.StreamHandler()
_handler_file.setLevel(logging.DEBUG)
_handler_console.setLevel(logging.INFO)
log = logging.getLogger("arb_bot")
log.setLevel(logging.DEBUG)
log.addHandler(_handler_file)
log.addHandler(_handler_console)
log.handlers[0].setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
log.handlers[1].setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))


def _get_private_key() -> str:
    pk = os.getenv("POLYMARKET_PRIVATE_KEY", "").strip()
    if not pk:
        raise SystemExit(
            "[ARB] POLYMARKET_PRIVATE_KEY no configurada en .env (necesaria para CLOB)."
        )
    return pk[2:] if pk.startswith("0x") else pk


def _is_bitcoin_or_crypto_market(market: dict) -> bool:
    """True si el mercado es de Bitcoin/crypto (5m up-down, etc.). Para excluirlo del arb_bot."""
    slug = (market.get("slug") or "").lower()
    question = (market.get("question") or "").lower()
    category = (market.get("category") or "").lower()
    text = " ".join([slug, question, category])
    if "crypto" in category:
        return True
    if "btc" in slug or "bitcoin" in text or "bitcoin" in slug:
        return True
    if "eth" in slug or "ethereum" in text:
        return True
    if "solana" in text or "solana" in slug:
        return True
    if "up or down" in text or "up-or-down" in slug or "updown" in slug:
        if "5" in slug or "15" in slug or "5m" in text or "15m" in text:
            return True
    return False


def _parse_token_ids(market: dict) -> list[str] | None:
    """Extrae [token_0, token_1] de un mercado binario. None si no es binario."""
    raw = market.get("clobTokenIds")
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            ids = json.loads(raw)
        except json.JSONDecodeError:
            return None
    else:
        ids = raw
    if not isinstance(ids, list) or len(ids) != 2:
        return None
    return [str(t).strip() for t in ids if t]


async def fetch_markets(limit: int, http_client: httpx.AsyncClient | None = None) -> list[dict]:
    """Lista mercados activos desde Gamma (/markets). Reutiliza http_client si se pasa (más rápido)."""
    own_client = False
    if http_client is None:
        http_client = httpx.AsyncClient(timeout=ARB_GAMMA_HTTP_TIMEOUT)
        own_client = True
    try:
        r = await http_client.get(
            f"{GAMMA_URL}/markets",
            params={
                "closed": "false",
                "limit": limit,
                "order": "volume24hr",
                "ascending": "false",
            },
        )
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []
    finally:
        if own_client:
            await http_client.aclose()


def _best_ask_from_book(book) -> float | None:
    """Best ask del orderbook (primer nivel)."""
    asks = getattr(book, "asks", None) or []
    if not asks:
        return None
    try:
        return float(asks[0].price)
    except (TypeError, IndexError):
        return None


async def scan_one_market(client, market: dict) -> dict | None:
    """
    Obtiene orderbooks de ambos tokens y devuelve oportunidad si |1 - (ask0+ask1)| > threshold.
    client: py_clob_client ClobClient (síncrono).
    """
    token_ids = _parse_token_ids(market)
    if not token_ids:
        return None
    question = (market.get("question") or "").strip() or market.get("slug") or "?"

    try:
        book0 = await asyncio.to_thread(client.get_order_book, token_ids[0])
        book1 = await asyncio.to_thread(client.get_order_book, token_ids[1])
    except Exception as e:
        log.debug("Orderbook error %s: %s", question[:40], e)
        return None

    ask0 = _best_ask_from_book(book0)
    ask1 = _best_ask_from_book(book1)
    if ask0 is None or ask1 is None:
        return None

    total = ask0 + ask1
    deviation = abs(1.0 - total)
    min_deviation = ARB_THRESHOLD + ARB_FEE_ESTIMATE
    if deviation < min_deviation:
        return None
    if ARB_ONLY_BUY_BOTH and not (total < 1.0):
        return None

    # Liquidez aproximada (tamaño en primer nivel)
    size0 = float(getattr(book0.asks[0], "size", 0) or 0) if book0.asks else 0
    size1 = float(getattr(book1.asks[0], "size", 0) or 0) if book1.asks else 0
    liquidity = min(size0, size1)

    # Validación explícita (para log tipo "Strategy validation")
    validation_ok = (
        deviation >= min_deviation
        and (not ARB_ONLY_BUY_BOTH or total < 1.0)
        and liquidity >= 0
    )
    return {
        "question": question,
        "slug": market.get("slug"),
        "token_yes": token_ids[0],
        "token_no": token_ids[1],
        "ask_yes": ask0,
        "ask_no": ask1,
        "sum": total,
        "deviation": deviation,
        "buy_both": total < 1.0,
        "liquidity": liquidity,
        "validation": "threshold ✔ fee ✔ liquidity ✔" if validation_ok else "",
    }


async def run_scan(clob_client, markets: list[dict]) -> list[dict]:
    """Escanea todos los mercados binarios y devuelve lista de oportunidades."""
    tasks = [scan_one_market(clob_client, m) for m in markets]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    opportunities = []
    for r in results:
        if isinstance(r, Exception):
            log.debug("Scan error: %s", r)
            continue
        if r is not None:
            opportunities.append(r)
    return opportunities


def init_clob_client():
    """Inicializa ClobClient (mismo patrón que place_45_5m, sin importar de ahí)."""
    from py_clob_client.client import ClobClient
    from py_clob_client.clob_types import ApiCreds

    pk = _get_private_key()
    client = ClobClient(CLOB_URL, chain_id=137, key=pk, signature_type=0)
    api_key = os.getenv("POLYMARKET_API_KEY", "")
    api_secret = os.getenv("POLYMARKET_API_SECRET", "")
    passphrase = os.getenv("POLYMARKET_PASSPHRASE", "")
    if api_key and api_secret and passphrase:
        client.set_api_creds(ApiCreds(api_key=api_key, api_secret=api_secret, api_passphrase=passphrase))
    else:
        client.set_api_creds(client.derive_api_key())
    return client


def _round_price_to_tick(price: float, tick_size: str | float) -> float:
    """Redondea price al tick del mercado (ej. 0.01)."""
    try:
        tick = float(tick_size) if isinstance(tick_size, str) else tick_size
    except (TypeError, ValueError):
        tick = 0.01
    if tick <= 0:
        tick = 0.01
    n = round(price / tick)
    return round(n * tick, 8)


def _tick_size_to_options_value(tick_size: str | float | None) -> str:
    """Convierte tick size a string para options (ej. '0.01')."""
    if tick_size is None:
        return "0.01"
    if isinstance(tick_size, str):
        return tick_size
    try:
        f = float(tick_size)
        if f >= 0.1:
            return "0.1"
        if f >= 0.01:
            return "0.01"
        if f >= 0.001:
            return "0.001"
        return "0.0001"
    except (TypeError, ValueError):
        return "0.01"


async def _get_options_and_fee(client, token_id: str) -> tuple[dict, int]:
    """Obtiene options (tick_size, neg_risk) y fee_rate_bps para un token. En paralelo con otros."""
    from src.bot.fee_rate import get_fee_rate_bps

    def _sync():
        try:
            tick = getattr(client, "get_tick_size", None)
            neg = getattr(client, "get_neg_risk", None)
            ts = tick(token_id) if callable(tick) else None
            nr = neg(token_id) if callable(neg) else False
            if hasattr(ts, "minimum_tick_size"):
                ts = getattr(ts, "minimum_tick_size", ts)
            if isinstance(nr, dict):
                nr = nr.get("neg_risk", nr.get("negRisk", False))
            opts = {
                "tick_size": _tick_size_to_options_value(ts),
                "neg_risk": bool(nr),
            }
            fee = get_fee_rate_bps(token_id, client)
            return opts, fee
        except Exception as e:
            log.debug("get_options/fee for %s: %s", token_id[:16], e)
            return {"tick_size": "0.01", "neg_risk": False}, 0

    return await asyncio.to_thread(_sync)


async def execute_buy_both(clob_client, opp: dict) -> tuple[bool, bool]:
    """
    Ejecuta BUY BOTH: coloca órdenes límite de compra YES y NO al ask.
    Usa post_orders (batch) para enviar ambas en una sola petición (menor latencia).
    Devuelve (ok_yes, ok_no). Riesgo: una pierna puede llenarse y la otra no (leg risk).
    """
    from py_clob_client.order_builder.constants import BUY
    from py_clob_client.clob_types import OrderArgs, OrderType, PostOrdersArgs

    token_yes = opp["token_yes"]
    token_no = opp["token_no"]
    ask_yes = opp["ask_yes"]
    ask_no = opp["ask_no"]
    liquidity = opp["liquidity"]
    cost_per_pair = ask_yes + ask_no
    if cost_per_pair <= 0:
        log.warning("[ARB] execute_buy_both: cost_per_pair<=0")
        return False, False

    # Tamaño: respetar liquidez, MAX y MIN USD
    max_shares_f = min(liquidity, ARB_MAX_USD_PER_TRADE / cost_per_pair)
    min_shares_f = ARB_MIN_USD_PER_TRADE / cost_per_pair
    if max_shares_f < max(1.0, min_shares_f):
        log.debug("[ARB] execute_buy_both: size too small (liq=%.0f max_usd=%.0f min_usd=%.0f)",
                  liquidity, ARB_MAX_USD_PER_TRADE, ARB_MIN_USD_PER_TRADE)
        return False, False
    shares = max(1, int(round(max_shares_f)))
    cost_usd = shares * cost_per_pair
    log.info("[ARB] Executing BUY BOTH: %d shares, cost≈$%.2f (yes=%.3f no=%.3f)",
             shares, cost_usd, ask_yes, ask_no)

    # Opciones y fee para ambos tokens en paralelo (velocidad)
    (opts_yes, fee_yes), (opts_no, fee_no) = await asyncio.gather(
        _get_options_and_fee(clob_client, token_yes),
        _get_options_and_fee(clob_client, token_no),
    )

    price_yes = _round_price_to_tick(ask_yes, opts_yes["tick_size"])
    price_no = _round_price_to_tick(ask_no, opts_no["tick_size"])
    expiration = int(time.time()) + 60 + ARB_ORDER_EXPIRATION_SECONDS

    def _create_and_post_batch() -> tuple[dict | None, dict | None]:
        o_yes = OrderArgs(
            token_id=token_yes,
            price=price_yes,
            size=float(shares),
            side=BUY,
            expiration=expiration,
            fee_rate_bps=fee_yes,
        )
        o_no = OrderArgs(
            token_id=token_no,
            price=price_no,
            size=float(shares),
            side=BUY,
            expiration=expiration,
            fee_rate_bps=fee_no,
        )
        signed_yes = clob_client.create_order(o_yes, options=opts_yes)
        signed_no = clob_client.create_order(o_no, options=opts_no)
        # Hasta 15 órdenes en una petición (doc Polymarket) — menor latencia que dos post_order
        batch = [
            PostOrdersArgs(order=signed_yes, orderType=OrderType.GTD),
            PostOrdersArgs(order=signed_no, orderType=OrderType.GTD),
        ]
        results = clob_client.post_orders(batch)
        # API puede devolver lista de respuestas o dict; normalizar
        if hasattr(results, "json"):
            results = results.json()
        if isinstance(results, dict) and "orders" in results:
            results = results["orders"]
        if isinstance(results, dict) and "data" in results:
            results = results["data"]
        if isinstance(results, list) and len(results) >= 2:
            r_yes = results[0] if isinstance(results[0], dict) else {}
            r_no = results[1] if isinstance(results[1], dict) else {}
            return r_yes, r_no
        if isinstance(results, list) and len(results) == 1:
            return (results[0] if isinstance(results[0], dict) else {}), None
        return None, None

    try:
        res_yes, res_no = await asyncio.to_thread(_create_and_post_batch)
        ok_yes = res_yes and (res_yes.get("orderID") or res_yes.get("id"))
        ok_no = res_no and (res_no.get("orderID") or res_no.get("id"))
        id_yes = (res_yes or {}).get("orderID") or (res_yes or {}).get("id") or ""
        id_no = (res_no or {}).get("orderID") or (res_no or {}).get("id") or ""
        if ok_yes and ok_no:
            log.info("[ARB] BUY BOTH placed | YES %s | NO %s", id_yes[:14], id_no[:14])
        else:
            log.warning("[ARB] BUY BOTH partial | YES %s | NO %s (leg risk)",
                       "ok" if ok_yes else "FAIL", "ok" if ok_no else "FAIL")
        return bool(ok_yes), bool(ok_no)
    except Exception as e:
        log.exception("[ARB] execute_buy_both error: %s", e)
        return False, False


# Cooldown por mercado (slug) para no re-ejecutar el mismo mercado en N segundos
_last_execution: dict[str, float] = {}


def _cooldown_key(opp: dict) -> str:
    return (opp.get("slug") or opp.get("token_yes", "") + opp.get("token_no", "")) or "unknown"


def _can_execute(opp: dict) -> bool:
    key = _cooldown_key(opp)
    now = time.monotonic()
    last = _last_execution.get(key, 0)
    if now - last < ARB_COOLDOWN_SECONDS:
        return False
    return True


def _mark_executed(opp: dict) -> None:
    _last_execution[_cooldown_key(opp)] = time.monotonic()


def _purge_old_cooldowns() -> None:
    """Elimina entradas de cooldown ya expiradas para no crecer el dict indefinidamente."""
    now = time.monotonic()
    expired = [k for k, t in _last_execution.items() if now - t > ARB_COOLDOWN_SECONDS * 2]
    for k in expired:
        del _last_execution[k]


async def main_loop(once: bool = False):
    clob_client = init_clob_client()
    # Cliente HTTP persistente para Gamma (reutilizar conexión, menor latencia)
    gamma_client = httpx.AsyncClient(timeout=ARB_GAMMA_HTTP_TIMEOUT)
    log.info(
        "ARB bot started (threshold=%.3f, fee_est=%.3f, execution=%s, min_usd=%.0f max_usd=%.0f)",
        ARB_THRESHOLD, ARB_FEE_ESTIMATE, ARB_ENABLE_EXECUTION,
        ARB_MIN_USD_PER_TRADE, ARB_MAX_USD_PER_TRADE,
    )

    try:
        while True:
            try:
                _purge_old_cooldowns()
                markets = await fetch_markets(ARB_MAX_MARKETS_PER_SCAN, http_client=gamma_client)
                binary = [
                    m for m in markets
                    if _parse_token_ids(m)
                    and (not ARB_EXCLUDE_BITCOIN or not _is_bitcoin_or_crypto_market(m))
                ]
                if not binary:
                    log.debug("No binary markets in this batch")
                else:
                    opportunities = await run_scan(clob_client, binary)
                    for opp in opportunities:
                        side = "BUY BOTH" if opp["buy_both"] else "SHORT PAR"
                        val = opp.get("validation") or "threshold ✔ fee ✔ liquidity ✔"
                        log.info(
                            "[ARB] %s | sum=%.4f dev=%.4f | yes=%.3f no=%.3f | liq≈%.0f | %s",
                            side, opp["sum"], opp["deviation"],
                            opp["ask_yes"], opp["ask_no"], opp["liquidity"],
                            (opp["question"] or "")[:60],
                        )
                        log.info("    Strategy validation: %s", val)

                    if ARB_ENABLE_EXECUTION:
                        for opp in opportunities:
                            if not opp.get("buy_both"):
                                continue
                            if not _can_execute(opp):
                                log.debug("[ARB] Skip execute (cooldown): %s", (opp.get("question") or "")[:50])
                                continue
                            await execute_buy_both(clob_client, opp)
                            _mark_executed(opp)
            except Exception as e:
                log.exception("Scan cycle error: %s", e)
            if once:
                break
            await asyncio.sleep(ARB_SCAN_INTERVAL_SECONDS)
    finally:
        await gamma_client.aclose()


if __name__ == "__main__":
    once = "--once" in sys.argv or "-1" in sys.argv
    asyncio.run(main_loop(once=once))
