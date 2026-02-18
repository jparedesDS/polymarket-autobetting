"""
Verifica conexión con Polymarket: órdenes, trades, balances.
Ejecutar: python scripts/verify_polymarket.py
"""

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)
os.chdir(PROJECT_ROOT)

from src.bot.colores import C
from dotenv import load_dotenv
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))


def init_clob_client():
    from py_clob_client.client import ClobClient
    from py_clob_client.clob_types import ApiCreds

    pk = os.environ.get("POLYMARKET_PRIVATE_KEY")
    if not pk:
        print("ERROR: POLYMARKET_PRIVATE_KEY no está en .env")
        return None

    client = ClobClient(
        "https://clob.polymarket.com",
        chain_id=137,
        key=pk,
        signature_type=0,
    )
    creds = client.derive_api_key()
    client.set_api_creds(creds)
    return client


def main():
    print(f"{C.B}{'═' * 55}{C.X}")
    print(f"{C.B}  VERIFICACIÓN POLYMARKET{C.X}")
    print(f"{C.B}{'═' * 55}{C.X}")

    client = init_clob_client()
    if not client:
        sys.exit(1)

    print(f"\n{C.G}1. Conexión API: OK{C.X} (credenciales derivadas)")

    # Órdenes
    try:
        orders = client.get_orders()
        live = [o for o in orders if o.get("status") == "LIVE"]
        matched = [o for o in orders if o.get("status") == "MATCHED"]
        other = [o for o in orders if o.get("status") not in ("LIVE", "MATCHED")]

        print(f"\n{C.B}2. ÓRDENES (API get_orders):{C.X}")
        print(f"   Total: {len(orders)}")
        print(f"   LIVE (en libro, esperando fill): {len(live)}")
        print(f"   MATCHED (ejecutadas): {len(matched)}")
        print(f"   Otras: {len(other)}")

        if live:
            print("\n   Órdenes LIVE (las que el bot colocó):")
            for o in live[:5]:
                print(f"     - asset={o.get('asset_id','')[:20]}... side={o.get('side')} "
                      f"size={o.get('original_size','?')} price={o.get('price','?')} status={o.get('status')}")
    except Exception as e:
        print(f"\n2. ÓRDENES: ERROR - {e}")

    # Trades (órdenes ejecutadas = movimiento real)
    try:
        trades = client.get_trades()
        print(f"\n{C.B}3. TRADES (órdenes ejecutadas = movimiento real):{C.X}")
        print(f"   Total trades: {len(trades)}")
        if trades:
            print("   Últimos 5:")
            for t in trades[:5]:
                print(f"     - {t.get('side')} {t.get('size','?')} @ {t.get('price','?')} "
                      f"match_time={t.get('match_time','')[:19]}")
        else:
            print("   (ningún trade = ninguna orden se ha ejecutado aún)")
    except Exception as e:
        print(f"\n3. TRADES: ERROR - {e}")

    # Balance (sample)
    try:
        from py_clob_client.clob_types import BalanceAllowanceParams, AssetType
        # Usamos un token de un mercado BTC 15m reciente
        import httpx
        r = httpx.get("https://gamma-api.polymarket.com/events", params={"slug": "btc-updown-15m-1771410600"}, timeout=10)
        if r.status_code == 200 and r.json():
            tokens = r.json()[0]["markets"][0].get("clobTokenIds")
            if isinstance(tokens, str):
                import json
                tokens = json.loads(tokens)
            if tokens:
                bal = client.get_balance_allowance(
                    BalanceAllowanceParams(asset_type=AssetType.CONDITIONAL, token_id=tokens[0], signature_type=0)
                )
                print(f"\n{C.B}4. BALANCE (ejemplo token BTC 15m):{C.X}")
                print(f"   balance={bal.get('balance','0')} (raw) = {int(bal.get('balance','0'))/1e6:.2f} shares")
    except Exception as e:
        print(f"\n4. BALANCE: ERROR - {e}")

    print(f"\n{C.B}{'═' * 55}{C.X}")
    print(f"{C.Y}IMPORTANTE:{C.X} ¿Por qué no ves movimiento en MetaMask?")
    print(f"{C.B}{'═' * 55}{C.X}")
    print("""
- Las ORDENES se colocan OFF-CHAIN (no generan tx en MetaMask).
- MetaMask solo muestra movimiento cuando:
  1. Depositas USDC en Polymarket (primera vez)
  2. Una orden se EJECUTA (FILL/MATCHED) - transferencia on-chain
  3. Redimes posiciones ganadoras

- Si tus ordenes estan LIVE pero no MATCHED = nadie ha vendido a tu precio 0.45.
  Es normal. Las ordenes limit a 0.45 pueden tardar en ejecutarse.

- Para verificar en la web:
  1. polymarket.com - conectar tu wallet
  2. Perfil - Activity / Orders
  3. Ahi veras ordenes LIVE y trades
""")


if __name__ == "__main__":
    main()
