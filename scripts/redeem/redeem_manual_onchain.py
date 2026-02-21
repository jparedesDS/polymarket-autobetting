"""
Redeem ON-CHAIN (sin relayer): tú firmas y envías la tx, pagas gas en POL.
Útil cuando el redeem oficial falla (relayer 429, límite diario) para retirar a tu cartera.

Requisitos: POL en Polygon para gas (wallet de POLYMARKET_PRIVATE_KEY).

Uso:
  python scripts/redeem/redeem_manual_onchain.py --all
  python scripts/redeem/redeem_manual_onchain.py --all --mode normal
  python scripts/redeem/redeem_manual_onchain.py --all --delay 3
"""
import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent
while _PROJECT_ROOT.name != "scripts":
    _PROJECT_ROOT = _PROJECT_ROOT.parent
PROJECT_ROOT = str(_PROJECT_ROOT.parent)
sys.path.insert(0, PROJECT_ROOT)
os.chdir(PROJECT_ROOT)

from dotenv import load_dotenv
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

DATA_API = "https://data-api.polymarket.com"


def get_wallet_address() -> str:
    try:
        from eth_account import Account
        pk = os.environ.get("POLYMARKET_PRIVATE_KEY", "")
        if not pk:
            return ""
        return Account.from_key(pk).address
    except Exception:
        return ""


async def fetch_redeemable_from_data_api(user_address: str, mode: str):
    import httpx
    by_condition = {}
    offset = 0
    limit = 500
    async with httpx.AsyncClient(timeout=30) as c:
        while True:
            r = await c.get(
                f"{DATA_API}/positions",
                params={"user": user_address, "redeemable": "true", "limit": limit, "offset": offset},
            )
            r.raise_for_status()
            positions = r.json()
            if not positions:
                break
            for pos in positions:
                cid = pos.get("conditionId")
                if not cid:
                    continue
                neg = pos.get("negativeRisk", pos.get("negRisk", False))
                if mode == "neg_risk" and not neg:
                    continue
                if mode == "normal" and neg:
                    continue
                size = float(pos.get("size") or 0)
                if cid not in by_condition:
                    by_condition[cid] = {
                        "neg_risk": neg,
                        "slug": pos.get("slug") or pos.get("eventSlug") or cid[:16],
                        "title": (pos.get("title") or "")[:60],
                        "total_size": 0,
                    }
                by_condition[cid]["total_size"] += size
            if len(positions) < limit:
                break
            offset += limit
            if offset >= 10000:
                break
            await asyncio.sleep(0.3)
    out = []
    for cid, data in by_condition.items():
        out.append({
            "mkt": {"conditionId": cid, "neg_risk": data["neg_risk"], "slug": data["slug"], "title": data["title"]},
            "up_bal": data["total_size"],
            "dn_bal": 0,
        })
    return out


def main():
    parser = argparse.ArgumentParser(description="Redeem on-chain (sin relayer); pagas gas en POL.")
    parser.add_argument("--mode", choices=("neg_risk", "normal", "both"), default="both")
    parser.add_argument("--all", action="store_true", help="Todas las posiciones redimibles (Data API)")
    parser.add_argument("--slugs", type=str, default="", help="Slugs separados por coma")
    parser.add_argument("--delay", type=float, default=2.0, help="Segundos entre cada redeem (default 2)")
    args = parser.parse_args()
    if not args.all and not args.slugs:
        args.all = True
        print("Usando --all (todas las posiciones redimibles).")

    pk = os.environ.get("POLYMARKET_PRIVATE_KEY")
    if not pk:
        print("ERROR: POLYMARKET_PRIVATE_KEY no está en .env")
        return 1

    from web3 import Web3
    from eth_account import Account
    from src.polygon_rpc import get_polygon_w3
    from src.redeem_onchain import redeem_one_market_onchain

    w3 = get_polygon_w3(timeout=15)
    if not w3.is_connected():
        print("ERROR: No se pudo conectar a Polygon. Revisa POLYGON_RPC en .env.")
        return 1
    print("Conectado a Polygon RPC.")
    account = Account.from_key(pk)
    pol_balance = w3.eth.get_balance(account.address)
    print(f"Wallet: {account.address}")
    print(f"POL (gas): {w3.from_wei(pol_balance, 'ether'):.4f} POL")
    if pol_balance < w3.to_wei(0.01, "ether"):
        print("AVISO: poco POL; puede fallar por gas.")

    if args.all:
        user_address = account.address
        print("Obteniendo posiciones redimibles (Data API)...")
        items = asyncio.run(fetch_redeemable_from_data_api(user_address, args.mode))
    else:
        print("ERROR: --slugs con on-chain no implementado (usa --all).")
        return 1

    if not items:
        print("No hay posiciones para redimir.")
        return 0
    print(f"Encontrados {len(items)} mercado(s). Enviando redeem on-chain...\n")

    ok_count = 0
    total_gas_pol = 0.0
    for i, it in enumerate(items):
        mkt = it["mkt"]
        slug = (mkt.get("title") or mkt.get("slug", ""))[:50]
        try:
            ok, tx_hash, gas_pol = redeem_one_market_onchain(mkt["conditionId"], mkt["neg_risk"])
        except Exception as e:
            ok, tx_hash, gas_pol = False, None, None
            print(f"[FAIL] {slug}  Error: {e}")
        if ok:
            ok_count += 1
            total_gas_pol += gas_pol or 0
            gas_str = f"  Gas: {gas_pol:.4f} POL" if gas_pol is not None else ""
            print(f"[OK] {slug}  https://polygonscan.com/tx/{tx_hash}{gas_str}")
        else:
            print(f"[FAIL] {slug}")
        if i < len(items) - 1:
            time.sleep(args.delay)

    print(f"\nRedimidos on-chain: {ok_count}/{len(items)}")
    if total_gas_pol > 0:
        print(f"Gas total: {total_gas_pol:.4f} POL")
    return 0


if __name__ == "__main__":
    sys.exit(main())
