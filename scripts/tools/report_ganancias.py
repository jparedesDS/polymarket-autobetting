"""
Reporte de ganancias estimadas desde trades CLOB (incl. BTC 15m).
Uso: python scripts/tools/report_ganancias.py
"""
import json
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

from src.bot.colores import C
from dotenv import load_dotenv
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))


def init_clob_client():
    from py_clob_client.client import ClobClient
    from py_clob_client.clob_types import ApiCreds

    pk = os.environ.get("POLYMARKET_PRIVATE_KEY")
    if not pk:
        print("ERROR: POLYMARKET_PRIVATE_KEY no esta en .env")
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


def get_btc_15m_token_ids():
    """Obtiene token IDs de mercados BTC 15m recientes para filtrar."""
    import httpx
    now = int(time.time())
    ref = 1771268400
    ts = ref
    while ts < now + 3600:
        ts += 900
    slugs = [f"btc-updown-15m-{ts + i*900}" for i in range(-12, 4)]

    token_ids = set()
    for slug in slugs:
        try:
            r = httpx.get(
                "https://gamma-api.polymarket.com/events",
                params={"slug": slug},
                timeout=10,
            )
            if r.status_code == 200 and r.json():
                tok = r.json()[0]["markets"][0].get("clobTokenIds")
                if isinstance(tok, str):
                    tok = json.loads(tok)
                if tok:
                    token_ids.update(str(x) for x in tok)
        except Exception:
            pass
    return token_ids


def main():
    print(f"{C.B}{'=' * 55}{C.X}")
    print(f"{C.B}  REPORTE DE GANANCIAS (estimado desde trades CLOB){C.X}")
    print(f"{C.B}{'=' * 55}{C.X}")

    client = init_clob_client()
    if not client:
        sys.exit(1)

    trades = client.get_trades()
    btc_tokens = get_btc_15m_token_ids()

    # Calcular P&L por trade
    total_buy_cost = 0.0
    total_sell_revenue = 0.0
    btc_buy = 0.0
    btc_sell = 0.0
    n_buy = 0
    n_sell = 0

    for t in trades:
        try:
            side = (t.get("side") or "").upper()
            size = float(t.get("size") or t.get("size_matched") or 0)
            price = float(t.get("price") or 0)
            asset = str(t.get("asset_id") or t.get("asset") or "")
            is_btc = (asset in btc_tokens) if btc_tokens else True

            if side == "BUY":
                cost = size * price
                total_buy_cost += cost
                n_buy += 1
                if is_btc:
                    btc_buy += cost
            elif side == "SELL":
                rev = size * price
                total_sell_revenue += rev
                n_sell += 1
                if is_btc:
                    btc_sell += rev
        except (TypeError, ValueError):
            pass

    pnl_trades = total_sell_revenue - total_buy_cost
    pnl_btc = btc_sell - btc_buy

    print(f"\n{C.B}Trades totales: {len(trades)}{C.X}")
    print(f"  {C.G}BUY: {n_buy}{C.X} | {C.R}SELL: {n_sell}{C.X}")
    print(f"\n{C.B}--- TODOS LOS MERCADOS ---{C.X}")
    print(f"  Coste total (BUY):  {C.G}${total_buy_cost:,.2f}{C.X}")
    print(f"  Ingresos (SELL):    {C.R}${total_sell_revenue:,.2f}{C.X}")
    pnl_color = C.G if pnl_trades >= 0 else C.R
    print(f"  P&L trades:         {pnl_color}${pnl_trades:,.2f}{C.X}")
    if btc_tokens:
        print(f"\n{C.B}--- SOLO BTC 15m (token_ids conocidos) ---{C.X}")
        print(f"  Coste BTC 15m:     {C.G}${btc_buy:,.2f}{C.X}")
        print(f"  Ingresos BTC 15m:  {C.R}${btc_sell:,.2f}{C.X}")
        pnl_btc_color = C.G if pnl_btc >= 0 else C.R
        print(f"  P&L BTC 15m:       {pnl_btc_color}${pnl_btc:,.2f}{C.X}")

    print(f"\n{C.B}{'=' * 55}{C.X}")
    print(f"{C.Y}NOTA:{C.X} Este P&L es de trades compra/venta en el CLOB.")
    print("Las REDENCIONES (cobrar $1 por share ganador) no aparecen aquí.")
    print("Revisa polymarket.com > Profile para el total.")
    print(f"{C.B}{'=' * 55}{C.X}")


if __name__ == "__main__":
    main()
