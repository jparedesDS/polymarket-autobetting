"""
Redeem manual: ejecuta todos los redeems pendientes (gasless) y termina.
No interrumpe place_45 ni copy_trader; puedes ejecutarlo cuando quieras.

Uso: python scripts/redeem/redeem_manual.py

Requisitos .env: POLYMARKET_PRIVATE_KEY, POLYMARKET_BUILDER_API_KEY, _SECRET, _PASSPHRASE
"""
import asyncio
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

import httpx

# Raíz del repo (funciona desde scripts/ o scripts/redeem/)
_PROJECT_ROOT = Path(__file__).resolve().parent
while _PROJECT_ROOT.name != "scripts":
    _PROJECT_ROOT = _PROJECT_ROOT.parent
PROJECT_ROOT = str(_PROJECT_ROOT.parent)
sys.path.insert(0, PROJECT_ROOT)

from src.bot.colores import C
from dotenv import load_dotenv
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

LOG_DIR = Path(PROJECT_ROOT) / "logs"
LOG_DIR.mkdir(exist_ok=True)
LOG_FILE = LOG_DIR / f"redeem_manual_{datetime.now().strftime('%Y%m%d')}.log"
log = logging.getLogger("redeem_manual")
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

# Constantes (igual que place_45 / copy_trader)
CTF_ADDRESS = "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045"
USDC_ADDRESS = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
POSITIONS_URL = "https://data-api.polymarket.com/positions"


def init_relayer():
    """Relayer gasless (Builder)."""
    from py_builder_relayer_client.client import RelayClient
    from py_builder_signing_sdk.config import BuilderConfig, BuilderApiKeyCreds
    bk = os.getenv("POLYMARKET_BUILDER_API_KEY", "")
    bs = os.getenv("POLYMARKET_BUILDER_SECRET", "")
    bp = os.getenv("POLYMARKET_BUILDER_PASSPHRASE", "")
    if not (bk and bs and bp):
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


async def redeem_market(relayer, condition_id: str, neg_risk: bool) -> bool:
    """Redeem una conditionId via relayer (gasless)."""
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
                log.info(" %s[REDEEM OK]%s Confirmado", C.C, C.X)
                return True
            if "FAILED" in state or "INVALID" in state:
                log.error(" %s[REDEEM FALLIDO]%s", C.C, C.X)
                return False
        log.warning(" %s[REDEEM]%s Timeout", C.C, C.X)
        return False
    except Exception:
        log.error(" %s[REDEEM ERROR]%s", C.C, C.X)
        return False


async def fetch_positions(wallet: str) -> list:
    """Obtiene posiciones del usuario desde la API de Polymarket."""
    if not wallet:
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


async def run():
    log.info("%sRedeem manual — una pasada, sin interrumpir otros bots%s", C.B, C.X)
    relayer = init_relayer()
    if not relayer:
        log.warning("%sSin credenciales Builder. Pon POLYMARKET_BUILDER_* en .env%s", C.Y, C.X)
        return
    try:
        from eth_account import Account
        pk = os.environ.get("POLYMARKET_PRIVATE_KEY", "")
        if not pk:
            log.error(" %sFalta POLYMARKET_PRIVATE_KEY en .env%s", C.R, C.X)
            return
        wallet = Account.from_key(pk).address
    except Exception:
        log.error(" %sError obteniendo wallet%s", C.R, C.X)
        return
    log.info(" %sWallet: %s%s", C.Y, wallet[:10] + "..." + wallet[-6:], C.X)
    positions = await fetch_positions(wallet)
    now = __import__("time").time()
    to_redeem = []
    seen_cid = set()

    def _end_date_ts(val):
        if val is None:
            return None
        try:
            t = float(val)
            if t > 1e12:
                t = t / 1000.0
            return t
        except (TypeError, ValueError):
            return None

    for pos in positions:
        cid = pos.get("conditionId") or pos.get("condition_id")
        if not cid or cid in seen_cid:
            continue
        size = float(pos.get("size") or 0)
        redeemable = pos.get("redeemable", False)
        end_ts = _end_date_ts(pos.get("endDate") or pos.get("end_date"))
        closed = redeemable or (end_ts is not None and end_ts < now)
        if not closed or size <= 0:
            continue
        seen_cid.add(cid)
        to_redeem.append({
            "conditionId": cid,
            "neg_risk": pos.get("negRisk", pos.get("neg_risk", False)),
            "title": (pos.get("title") or pos.get("slug") or "?")[:50],
        })
    if not to_redeem:
        log.info(" %sNada que redimir.%s", C.G, C.X)
        return
    log.info(" %sEncontradas %d posicion(es) por redimir.%s", C.B, len(to_redeem), C.X)
    ok_count = 0
    for item in to_redeem:
        log.info(" %s[REDEEM]%s %s", C.C, C.X, item["title"])
        if await redeem_market(relayer, item["conditionId"], item["neg_risk"]):
            ok_count += 1
    log.info("%sRedeem manual terminado: %d/%d OK%s", C.B, ok_count, len(to_redeem), C.X)


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        log.info("\n%sCancelado.%s", C.Y, C.X)
