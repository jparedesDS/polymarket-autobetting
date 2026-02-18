"""
Bot BTC 5m: órdenes 45c en UP y DOWN. Misma lógica que place_45.py pero mercados 5 min.
Config sostenible (reserva + límite exposición). Auto-redeem vía relayer gasless.

Usage: python scripts/place_45_5m.py
"""

import asyncio
import json
import logging
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

import httpx

# Add project root to path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from src.bot.colores import C
from src.bot.ws_book_feed import WSBookFeed

from dotenv import load_dotenv
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

# --- Logging setup ---
LOG_DIR = Path(PROJECT_ROOT) / "logs"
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

# Wallet (para resumen USDC.e al salir)
WALLET_ADDRESS = ""

# Session stats
SESSION_STATS = {
    "start": datetime.now().isoformat(),
    "orders_placed": 0,
    "orders_failed": 0,
    "bail_outs": 0,
    "redemptions": 0,
    "total_cost_estimate": 0.0,
    "total_gain_estimate": 0.0,
    "errors": [],
}

# --- Config: mercados 5 min ---
MARKET_INTERVAL = 300  # 5 min
SLUG_PREFIX = "btc-updown-5m"
TOTAL_BUDGET = 70
RESERVE_PCT = 0.20
MAX_MARKETS_EXPOSURE = 3  # más mercados simultáneos (resuelven en 5 min)
PCT_UP = 0.50
PCT_DOWN = 0.50
PRICE = 0.45

USABLE_BUDGET = TOTAL_BUDGET * (1 - RESERVE_PCT)
BUDGET_PER_MARKET = USABLE_BUDGET / MAX_MARKETS_EXPOSURE
SHARES_UP = max(1, int((BUDGET_PER_MARKET * PCT_UP) / PRICE))
SHARES_DOWN = max(1, int((BUDGET_PER_MARKET * PCT_DOWN) / PRICE))
BAIL_PRICE = 0.72
GAMMA_URL = "https://gamma-api.polymarket.com"
REF_EPOCH = 1771268400  # epoch anchor (alineado a 5 min)
CTF_ADDRESS = "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045"
USDC_ADDRESS = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
POLYGON_RPC = "https://polygon-rpc.com"


def get_usdc_balance(wallet_address: str) -> float:
    """Obtiene saldo USDC.e en Polygon para la wallet (MetaMask EOA)."""
    try:
        from web3 import Web3
        w3 = Web3(Web3.HTTPProvider(POLYGON_RPC))
        data = "0x70a08231" + wallet_address[2:].zfill(64)
        result = w3.eth.call({"to": Web3.to_checksum_address(USDC_ADDRESS), "data": data})
        return int(result.hex(), 16) / 1e6
    except Exception:
        return -1.0


def next_market_timestamps(now_ts: int) -> list[int]:
    """Return [currently_trading, next, after_that] 5m market timestamps."""
    ts = REF_EPOCH
    while ts < now_ts:
        ts += MARKET_INTERVAL
    return [ts - MARKET_INTERVAL, ts, ts + MARKET_INTERVAL]


async def get_market_info(slug: str) -> dict:
    """Fetch market info from gamma API."""
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.get(f"{GAMMA_URL}/events", params={"slug": slug})
        r.raise_for_status()
        data = r.json()
        if not data:
            raise ValueError(f"No event found for slug: {slug}")
        m = data[0]["markets"][0]
        tokens = json.loads(m["clobTokenIds"]) if isinstance(m["clobTokenIds"], str) else m["clobTokenIds"]
        return {
            "up_token": tokens[0],
            "dn_token": tokens[1],
            "title": m.get("question", slug),
            "conditionId": m.get("conditionId", ""),
            "closed": m.get("closed", False),
            "neg_risk": m.get("negRisk", False),
        }


def init_clob_client():
    """Initialize py-clob-client SDK."""
    from py_clob_client.client import ClobClient
    from py_clob_client.clob_types import ApiCreds

    pk = os.environ["POLYMARKET_PRIVATE_KEY"]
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
        log.info("Derived API creds from private key")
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
        log.warning("No builder creds — auto-redeem disabled")
        return None
    builder_config = BuilderConfig(
        local_builder_creds=BuilderApiKeyCreds(key=bk, secret=bs, passphrase=bp)
    )
    return RelayClient(
        relayer_url="https://relayer-v2.polymarket.com",
        chain_id=137,
        private_key=os.environ["POLYMARKET_PRIVATE_KEY"],
        builder_config=builder_config,
    )


def place_order(client, token_id: str, side_label: str, shares: float, price: float):
    """Place a single limit buy order. Returns order ID or None."""
    from py_clob_client.order_builder.constants import BUY
    from py_clob_client.clob_types import OrderArgs, OrderType

    expiration = int(time.time()) + 3600
    order_args = OrderArgs(
        token_id=token_id,
        price=price,
        size=round(shares, 1),
        side=BUY,
        expiration=expiration,
    )
    try:
        signed = client.create_order(order_args)
        result = client.post_order(signed, OrderType.GTD)
        oid = result.get("orderID", result.get("id", ""))
        if oid:
            cost = shares * price
            SESSION_STATS["orders_placed"] += 1
            SESSION_STATS["total_cost_estimate"] += cost
            log.info(" %s[COMPRA]%s %s %.0f @ %.2f [%s] coste=$%.2f", C.G, C.X, side_label, shares, price, oid[:12], cost)
            return oid
        else:
            SESSION_STATS["orders_failed"] += 1
            SESSION_STATS["errors"].append({"type": "no_order_id", "side": side_label, "result": str(result)[:200]})
            log.warning(" %s no order ID: %s", side_label, result)
    except Exception as e:
        SESSION_STATS["orders_failed"] += 1
        SESSION_STATS["errors"].append({"type": "place_order", "side": side_label, "error": f"{type(e).__name__}: {e}"})
        log.error(" %s order failed: %s", side_label, e)
    return None


def sell_at_bid(client, token_id: str, shares: float, side_label: str) -> str | None:
    """Place a limit SELL at the current best bid. Returns order ID or None."""
    from py_clob_client.order_builder.constants import SELL
    from py_clob_client.clob_types import OrderArgs, OrderType

    try:
        book = client.get_order_book(token_id)
        if shares < 0.5:
            log.warning(" %s[VENTA]%s %s — shares insuficientes (%.4f)", C.R, C.X, side_label, shares)
            return None
        if not book.bids:
            SESSION_STATS["errors"].append({"type": "sell_no_bids", "side": side_label})
            log.warning(" %s[VENTA]%s %s — sin bids donde vender", C.R, C.X, side_label)
            return None
        best_bid = float(book.bids[0].price)
        if best_bid <= 0:
            log.warning(" %s[VENTA]%s %s — bid inválido (%.4f)", C.R, C.X, side_label, best_bid)
            return None
        pnl_est = (best_bid - PRICE) * shares
        log.info(" %s[VENTA]%s %s %.0f @ %.2f (mejor bid)", C.R, C.X, side_label, shares, best_bid)
        log.info(" %s  └─ Precio recibido: $%.2f/unidad | Ingreso: $%.2f | Est. PnL: $%.2f%s",
                 C.M, best_bid, best_bid * shares, pnl_est, C.X)

        size_int = max(1, int(round(shares)))
        order_args = OrderArgs(
            token_id=token_id,
            price=best_bid,
            size=float(size_int),
            side=SELL,
            expiration=int(time.time()) + 300,
        )
        signed = client.create_order(order_args)
        result = client.post_order(signed, OrderType.GTD)
        oid = result.get("orderID", result.get("id", ""))
        if oid:
            SESSION_STATS["total_gain_estimate"] += pnl_est
            log.info(" %s[VENTA colocada]%s [%s] est.PnL=$%.2f", C.R, C.X, oid[:12], pnl_est)
            return oid
        else:
            SESSION_STATS["errors"].append({"type": "sell_no_order_id", "side": side_label})
            log.warning(" %s[VENTA]%s %s — sin order ID", C.R, C.X, side_label)
    except Exception as e:
        err_full = (
            getattr(e, "error_message", None)
            or getattr(e, "message", None)
            or (e.args[0] if e.args else None)
            or str(e)
        )
        SESSION_STATS["errors"].append({"type": "sell", "side": side_label, "error": str(err_full)[:300]})
        log.error(" %s[VENTA FALLIDA]%s %s — %s", C.R, C.X, side_label, err_full)
    return None


def cancel_market_orders(client, token_ids: set):
    """Cancel all live orders for the given token IDs."""
    try:
        orders = client.get_orders()
        to_cancel = [o["id"] for o in orders
                  if o.get("status") == "LIVE"
                  and o.get("asset_id") in token_ids
                  and "id" in o]
        if to_cancel:
            client.cancel_orders(to_cancel)
            log.info(" %sCanceladas %d orden(es)%s", C.Y, len(to_cancel), C.X)
    except Exception as e:
        SESSION_STATS["errors"].append({"type": "cancel", "error": str(e)})
        log.error(" Error al cancelar: %s", e)


async def check_bail_out(client, ws_feed: WSBookFeed, past_markets: dict):
    """If one side > 72c and other side has 0 balance → cancel + sell filled side."""
    for ts, info in list(past_markets.items()):
        if info.get("bailed") or info.get("redeemed"):
            continue
        up_token = info.get("up_token", "")
        dn_token = info.get("dn_token", "")
        if not up_token or not dn_token:
            continue
        if info.get("closed"):
            continue

        up_ask = ws_feed.get_best_ask(up_token)
        dn_ask = ws_feed.get_best_ask(dn_token)
        if up_ask is None or dn_ask is None:
            continue
        if up_ask <= BAIL_PRICE and dn_ask <= BAIL_PRICE:
            continue

        try:
            up_bal = check_token_balance(client, up_token)
            dn_bal = check_token_balance(client, dn_token)
        except Exception:
            continue

        bail = False
        if dn_ask > BAIL_PRICE and dn_bal == 0 and up_bal >= 0.5:
            SESSION_STATS["bail_outs"] += 1
            log.info(" %s[BAIL-OUT]%s DN ask=%.2f > %.2f, DN sin fill. Vendiendo UP %.0f shares (ts=%d)",
                     C.M, C.X, dn_ask, BAIL_PRICE, up_bal, ts)
            cancel_market_orders(client, {up_token, dn_token})
            sell_at_bid(client, up_token, up_bal, "UP")
            bail = True
        elif up_ask > BAIL_PRICE and up_bal == 0 and dn_bal >= 0.5:
            SESSION_STATS["bail_outs"] += 1
            log.info(" %s[BAIL-OUT]%s UP ask=%.2f > %.2f, UP sin fill. Vendiendo DN %.0f shares (ts=%d)",
                     C.M, C.X, up_ask, BAIL_PRICE, dn_bal, ts)
            cancel_market_orders(client, {up_token, dn_token})
            sell_at_bid(client, dn_token, dn_bal, "DN")
            bail = True

        if bail:
            info["bailed"] = True


async def redeem_market(relayer, condition_id: str, neg_risk: bool) -> bool:
    """Redeem resolved positions via gasless relayer. Returns True on success."""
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
        log.info(" %s[REDEEM]%s Enviado: %s", C.C, C.X, resp.transaction_id)

        for _ in range(20):
            await asyncio.sleep(3)
            status = relayer.get_transaction(resp.transaction_id)
            if isinstance(status, list):
                status = status[0]
            state = status.get("state", "")
            if "CONFIRMED" in state:
                log.info(" %s[REDEEM OK]%s Confirmado: %s", C.C, C.X, status.get("transactionHash", "")[:20])
                return True
            if "FAILED" in state or "INVALID" in state:
                err = status.get("errorMsg", "")[:80]
                SESSION_STATS["errors"].append({"type": "redeem_failed", "error": err})
                log.error(" %s[REDEEM FALLIDO]%s %s", C.C, C.X, err)
                return False
        SESSION_STATS["errors"].append({"type": "redeem_timeout", "error": "timeout"})
        log.warning(" %s[REDEEM]%s Timeout — revisar manualmente", C.C, C.X)
        return False
    except Exception as e:
        SESSION_STATS["errors"].append({"type": "redeem", "error": str(e)})
        log.error(" %s[REDEEM ERROR]%s %s", C.C, C.X, e)
        return False


def check_token_balance(client, token_id: str) -> float:
    """Check CTF token balance via CLOB API (returns shares)."""
    from py_clob_client.clob_types import BalanceAllowanceParams, AssetType
    try:
        bal = client.get_balance_allowance(
            BalanceAllowanceParams(asset_type=AssetType.CONDITIONAL, token_id=token_id, signature_type=0)
        )
        return int(bal.get("balance", "0")) / 1e6
    except Exception:
        return 0.0


async def try_redeem_all(client, relayer, past_markets: dict):
    """Check all past markets and redeem any with unredeemed balances."""
    if not relayer:
        return

    redeemed = []
    for ts, info in list(past_markets.items()):
        if info.get("redeemed"):
            continue

        slug = f"{SLUG_PREFIX}-{ts}"
        try:
            mkt = await get_market_info(slug)
        except Exception:
            continue

        info["closed"] = mkt["closed"]
        if not mkt["closed"]:
            continue

        up_bal = check_token_balance(client, mkt["up_token"])
        dn_bal = check_token_balance(client, mkt["dn_token"])

        if up_bal <= 0 and dn_bal <= 0:
            info["redeemed"] = True
            continue

        cost_est = (up_bal + dn_bal) * PRICE
        gain_est = max(up_bal, dn_bal) * 1.0 - cost_est
        log.info(" %s[REDEEM]%s %s (UP=%.1f, DN=%.1f) est.ganancia=$%.2f",
                 C.C, C.X, mkt["title"][:50], up_bal, dn_bal, gain_est)

        ok = await redeem_market(relayer, mkt["conditionId"], mkt.get("neg_risk", False))
        if ok:
            SESSION_STATS["redemptions"] += 1
            SESSION_STATS["total_gain_estimate"] += gain_est
            info["redeemed"] = True
            redeemed.append(ts)
            log.info(" %s[REDEEM OK]%s ganancia=$%.2f | total_est=$%.2f", C.C, C.X, gain_est, SESSION_STATS["total_gain_estimate"])

    if redeemed:
        log.info(" %s[Redeemidos %d mercado(s)]%s", C.C, len(redeemed), C.X)


def _log_session_summary(wallet_address: str = ""):
    """Escribe resumen de sesión a logs."""
    net = SESSION_STATS["total_gain_estimate"] - SESSION_STATS["total_cost_estimate"]
    usdc = get_usdc_balance(wallet_address) if wallet_address else -1
    log.info("")
    log.info("%s═══ RESUMEN DE SESIÓN [5m] ═══%s", C.B, C.X)
    if usdc >= 0:
        log.info(" %sUSDC.e (MetaMask): $%.2f%s", C.Y, usdc, C.X)
    log.info(" %sÓrdenes: %d | Fallidas: %d | Bail-outs: %d | Redeems: %d%s",
             C.B, SESSION_STATS["orders_placed"], SESSION_STATS["orders_failed"],
             SESSION_STATS["bail_outs"], SESSION_STATS["redemptions"], C.X)
    net_color = C.G if net >= 0 else C.R
    log.info(" %sCoste est.: $%.2f | Ganancia est.: $%.2f | Net: %s$%.2f%s",
             C.B, SESSION_STATS["total_cost_estimate"], SESSION_STATS["total_gain_estimate"], net_color, net, C.X)
    log.info(" %sErrores: %d%s", C.B, len(SESSION_STATS["errors"]), C.X)
    for i, e in enumerate(SESSION_STATS["errors"][-10:], 1):
        log.info("  [%d] %s", i, e)
    log.info("%s════════════════════════%s", C.B, C.X)


async def run():
    global WALLET_ADDRESS
    log.info("%sArchivo de log: %s%s", C.B, LOG_FILE, C.X)
    log.info("%sInicializando SDK (mercados BTC 5m)...%s", C.B, C.X)
    client = init_clob_client()
    relayer = init_relayer()

    wallet_address = ""
    try:
        from eth_account import Account
        pk = os.environ.get("POLYMARKET_PRIVATE_KEY", "")
        if pk:
            wallet_address = Account.from_key(pk).address
            WALLET_ADDRESS = wallet_address
            usdc_bal = get_usdc_balance(wallet_address)
            if usdc_bal >= 0:
                log.info(" %sUSDC.e (MetaMask):%s $%.2f", C.Y, C.X, usdc_bal)
    except Exception:
        pass

    log.info("%sSDK listo [5m]. Total: $%.0f | Usable: $%.1f | Por mercado: $%.1f | UP: %d DN: %d @ %.2f%s",
             C.B, TOTAL_BUDGET, USABLE_BUDGET, BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN, PRICE, C.X)
    if relayer:
        log.info("Auto-redeem enabled (gasless relayer).\n")
    else:
        log.info("Auto-redeem DISABLED (no builder creds).\n")

    ws_feed = WSBookFeed()
    placed_markets = set()
    past_markets = {}
    loop_count = 0

    now = int(time.time())
    log.info("%sBuscando mercados 5m recientes con posiciones por redimir...%s", C.B, C.X)
    scan_ts = REF_EPOCH
    while scan_ts < now - 7200:
        scan_ts += MARKET_INTERVAL
    while scan_ts < now:
        slug = f"{SLUG_PREFIX}-{scan_ts}"
        try:
            mkt = await get_market_info(slug)
            past_markets[scan_ts] = {
                "redeemed": False,
                "up_token": mkt["up_token"],
                "dn_token": mkt["dn_token"],
            }
            placed_markets.add(scan_ts)
        except Exception:
            pass
        scan_ts += MARKET_INTERVAL
    log.info("%sEncontrados %d mercados 5m para seguir (redemption).%s\n", C.B, len(past_markets), C.X)

    last_ws_prices = {}

    while True:
        now = int(time.time())
        timestamps = next_market_timestamps(now)

        for ts in timestamps:
            if ts in placed_markets:
                continue

            slug = f"{SLUG_PREFIX}-{ts}"

            try:
                mkt = await get_market_info(slug)
            except Exception as e:
                SESSION_STATS["errors"].append({"type": "get_market", "slug": slug[:30], "error": str(e)[:100]})
                log.debug("Market %s not available yet: %s", slug, e)
                continue

            secs_until = ts - now

            log.info("%s%s%s", C.B, "═" * 55, C.X)
            log.info("%s MERCADO [5m]: %s%s", C.B, mkt["title"][:50], C.X)
            log.info("%s Slug: %s | Empieza en: %ds%s", C.B, slug, max(0, secs_until), C.X)

            if not ws_feed.is_connected:
                await ws_feed.start([mkt["up_token"], mkt["dn_token"]])
            else:
                await ws_feed.subscribe([mkt["up_token"], mkt["dn_token"]])

            up_bal = check_token_balance(client, mkt["up_token"])
            dn_bal = check_token_balance(client, mkt["dn_token"])
            if up_bal > 0 or dn_bal > 0:
                log.info(" %sYa tienes posición (UP=%.1f, DN=%.1f) — omitiendo%s", C.Y, up_bal, dn_bal, C.X)
                placed_markets.add(ts)
                past_markets[ts] = {"redeemed": False, "up_token": mkt["up_token"], "dn_token": mkt["dn_token"]}
                continue

            try:
                live_orders = client.get_orders()
                market_tokens = {mkt["up_token"], mkt["dn_token"]}
                existing = [o for o in live_orders
                            if o.get("status") == "LIVE"
                            and o.get("asset_id") in market_tokens]
                if existing:
                    log.info(" %sEste mercado ya tiene %d orden(es) en libro — omitiendo%s", C.Y, len(existing), C.X)
                    placed_markets.add(ts)
                    past_markets[ts] = {"redeemed": False, "up_token": mkt["up_token"], "dn_token": mkt["dn_token"]}
                    continue
                live_asset_ids = {o["asset_id"] for o in live_orders
                                 if o.get("status") == "LIVE" and o.get("asset_id")}
                markets_with_orders = len(live_asset_ids) // 2
                if markets_with_orders >= MAX_MARKETS_EXPOSURE:
                    log.info(" %sLímite exposición (%d mercados) — omitiendo %s%s", C.Y, MAX_MARKETS_EXPOSURE, slug[:35], C.X)
                    continue
            except Exception:
                pass

            up_id = place_order(client, mkt["up_token"], "UP ", SHARES_UP, PRICE)
            dn_id = place_order(client, mkt["dn_token"], "DOWN", SHARES_DOWN, PRICE)

            placed = (1 if up_id else 0) + (1 if dn_id else 0)
            log.info(" %sListo: %d órdenes colocadas. Coste máx. este mercado: $%.2f%s", C.G, placed, BUDGET_PER_MARKET, C.X)
            log.info("")

            placed_markets.add(ts)
            past_markets[ts] = {"redeemed": False, "up_token": mkt["up_token"], "dn_token": mkt["dn_token"]}

        await check_bail_out(client, ws_feed, past_markets)

        for ts, info in past_markets.items():
            if info.get("bailed") or info.get("redeemed"):
                continue
            up_ask = ws_feed.get_best_ask(info.get("up_token", ""))
            dn_ask = ws_feed.get_best_ask(info.get("dn_token", ""))
            if up_ask is not None or dn_ask is not None:
                log.info(" %s[%d]%s Precios WS: UP ask=%.2f | DN ask=%.2f", C.B, ts, C.X, up_ask or 0, dn_ask or 0)
                last_ws_prices[ts] = (up_ask, dn_ask)

        await try_redeem_all(client, relayer, past_markets)

        loop_count += 1
        if loop_count % 20 == 0 and loop_count > 0:
            _log_session_summary(wallet_address)

        await asyncio.sleep(3)

        past_markets = {ts: v for ts, v in past_markets.items() if ts > now - 7200}
        placed_markets = {ts for ts in placed_markets if ts > now - MARKET_INTERVAL}


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        log.info("\n%sDetenido por el usuario.%s", C.Y, C.X)
        _log_session_summary(WALLET_ADDRESS)
