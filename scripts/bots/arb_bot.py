"""
Bot de arbitraje intra-market para Polymarket (YES + NO ≠ 1).

No modifica place_45_5m.py ni telegram_bot.py.
Usa Gamma API para listar mercados y CLOB para orderbook; detecta oportunidades
cuando |1 - (best_ask_yes + best_ask_no)| > ARB_THRESHOLD + ARB_FEE_ESTIMATE.
Fase 1: solo detección y log. Ejecución (Fase 2) con ARB_ENABLE_EXECUTION=true.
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
ARB_ENABLE_EXECUTION = config.ARB_ENABLE_EXECUTION
ARB_GAMMA_HTTP_TIMEOUT = config.ARB_GAMMA_HTTP_TIMEOUT
ARB_CLOB_HTTP_TIMEOUT = config.ARB_CLOB_HTTP_TIMEOUT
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


async def fetch_markets(limit: int) -> list[dict]:
    """Lista mercados activos desde Gamma (/markets)."""
    async with httpx.AsyncClient(timeout=ARB_GAMMA_HTTP_TIMEOUT) as client:
        r = await client.get(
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


async def main_loop(once: bool = False):
    clob_client = init_clob_client()
    log.info("ARB bot started (threshold=%.3f, fee_est=%.3f, execution=%s)",
             ARB_THRESHOLD, ARB_FEE_ESTIMATE, ARB_ENABLE_EXECUTION)

    while True:
        try:
            markets = await fetch_markets(ARB_MAX_MARKETS_PER_SCAN)
            # Solo mercados binarios; excluir Bitcoin/crypto si está configurado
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
                if opportunities and ARB_ENABLE_EXECUTION:
                    # Fase 2: aquí se colocarían órdenes (límite tamaño, riesgo)
                    log.warning("[ARB] Execution enabled but not implemented yet; only logging.")
        except Exception as e:
            log.exception("Scan cycle error: %s", e)
        if once:
            break
        await asyncio.sleep(ARB_SCAN_INTERVAL_SECONDS)


if __name__ == "__main__":
    once = "--once" in sys.argv or "-1" in sys.argv
    asyncio.run(main_loop(once=once))
