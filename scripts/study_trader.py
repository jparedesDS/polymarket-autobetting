"""
Estudio de un trader en Polymarket: BUY vs SELL, volumen, si espera cierre o vende antes.
Incluye tabla por mercado (este mes) para ajustar COPY_TRADER_MAX_USD_PER_MARKET.

Uso: python scripts/study_trader.py 0x594edb9112f526fa6a80b8f858a6379c8a2c1c11
"""
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import httpx

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

DATA_API = "https://data-api.polymarket.com"


def fetch_activity(user: str, side: str | None = None, limit: int = 500, offset: int = 0) -> list:
    params = {"user": user, "type": "TRADE", "limit": limit, "offset": offset}
    if side:
        params["side"] = side
    r = httpx.get(f"{DATA_API}/activity", params=params, timeout=20)
    r.raise_for_status()
    data = r.json()
    return data if isinstance(data, list) else []


def fetch_positions(user: str) -> list:
    r = httpx.get(f"{DATA_API}/positions", params={"user": user}, timeout=20)
    r.raise_for_status()
    data = r.json()
    return data if isinstance(data, list) else []


def fetch_all_trades(user: str, max_pages: int = 6) -> tuple[list, list]:
    """Recoge BUY y SELL por separado (la API ordena por tiempo; sin filtro pueden salir solo BUYs recientes)."""
    all_buys, all_sells = [], []
    for side_label, side_param in [("BUY", "BUY"), ("SELL", "SELL")]:
        for page in range(max_pages):
            offset = page * 500
            try:
                batch = fetch_activity(user, side=side_param, limit=500, offset=offset)
            except httpx.HTTPStatusError:
                break
            if not batch:
                break
            if side_param == "BUY":
                all_buys.extend(batch)
            else:
                all_sells.extend(batch)
            if len(batch) < 500:
                break
    return all_buys, all_sells


def _ts_sec(t: dict) -> int:
    """Timestamp del trade en segundos."""
    ts = t.get("timestamp") or t.get("createdAt") or 0
    if ts > 1e12:
        ts = ts / 1000.0
    return int(ts)


def _this_month_range() -> tuple[int, int]:
    """(inicio, fin) del mes actual en segundos UTC."""
    now = datetime.now(timezone.utc)
    start = datetime(now.year, now.month, 1, tzinfo=timezone.utc).timestamp()
    if now.month == 12:
        end = datetime(now.year + 1, 1, 1, tzinfo=timezone.utc).timestamp()
    else:
        end = datetime(now.year, now.month + 1, 1, tzinfo=timezone.utc).timestamp()
    return int(start), int(end)


def main():
    if len(sys.argv) < 2:
        print("Uso: python scripts/study_trader.py <address>")
        print("Ejemplo: python scripts/study_trader.py 0x594edb9112f526fa6a80b8f858a6379c8a2c1c11")
        sys.exit(1)
    user = sys.argv[1].strip()
    if not user.startswith("0x"):
        user = "0x" + user

    print(f"\nCargando actividad y posiciones para {user[:10]}...{user[-6:]}\n")
    buys, sells = fetch_all_trades(user)
    positions = fetch_positions(user)

    # Agregados
    total_buy_usd = sum(float(t.get("usdcSize") or 0) for t in buys)
    total_sell_usd = sum(float(t.get("usdcSize") or 0) for t in sells)
    n_buys = len(buys)
    n_sells = len(sells)

    # Mercados unicos por lado (por conditionId para comparar)
    cid_buy = set(t.get("conditionId") for t in buys if t.get("conditionId"))
    cid_sell = set(t.get("conditionId") for t in sells if t.get("conditionId"))
    markets_both = cid_buy & cid_sell
    markets_only_buy = cid_buy - cid_sell
    markets_buy = set((t.get("conditionId"), t.get("slug") or t.get("title") or "?") for t in buys)
    markets_sell = set((t.get("conditionId"), t.get("slug") or t.get("title") or "?") for t in sells)

    # Posiciones: abiertas vs cerradas (redeemable)
    open_pos = [p for p in positions if float(p.get("size") or 0) > 0 and not p.get("redeemable")]
    closed_redeemable = [p for p in positions if float(p.get("size") or 0) > 0 and p.get("redeemable")]
    closed_zero = [p for p in positions if float(p.get("size") or 0) == 0]

    # Precio medio SELL (cerca de 1 = vende al cierre / ganador)
    sell_prices = [float(t.get("price") or 0) for t in sells if t.get("price")]
    avg_sell_price = sum(sell_prices) / len(sell_prices) if sell_prices else 0

    # Pseudónimo si viene en el primer trade
    pseudonym = (buys[0].get("pseudonym") or sells[0].get("pseudonym") if (buys or sells) else "") or "—"

    # --- Tabla resumen ---
    print("=" * 70)
    print("  ESTUDIO TRADER POLYMARKET")
    print("=" * 70)
    print(f"  Address (proxy/wallet): {user}")
    print(f"  Pseudónimo (API):       {pseudonym}")
    print()
    print("-" * 70)
    print("  RESUMEN DE ACTIVIDAD (trades)")
    print("-" * 70)
    print(f"  | {'Métrica':<40} | {'Valor':>20} |")
    print(f"  | {'-'*40} | {'-'*20} |")
    print(f"  | {'Total COMPRAS (BUY)':<40} | {n_buys:>20} |")
    print(f"  | {'Total VENTAS (SELL)':<40} | {n_sells:>20} |")
    print(f"  | {'Volumen BUY (USDC)':<40} | ${total_buy_usd:>18,.2f} |")
    print(f"  | {'Volumen SELL (USDC)':<40} | ${total_sell_usd:>18,.2f} |")
    print(f"  | {'Precio medio SELL':<40} | {avg_sell_price:>19.4f} |")
    print(f"  | {'Mercados distintos (BUY)':<40} | {len(markets_buy):>20} |")
    print(f"  | {'Mercados distintos (SELL)':<40} | {len(markets_sell):>20} |")
    print(f"  | {'Mercados con BUY y SELL (mismo conditionId)':<40} | {len(markets_both):>20} |")
    print(f"  | {'Mercados solo BUY (nunca SELL)':<40} | {len(markets_only_buy):>20} |")
    print("-" * 70)
    print()
    print("-" * 70)
    print("  POSICIONES (snapshot)")
    print("-" * 70)
    print(f"  | {'Abiertas (size>0, no redeemable)':<40} | {len(open_pos):>20} |")
    print(f"  | {'Cerradas pendientes redeem':<40} | {len(closed_redeemable):>20} |")
    print(f"  | {'Cerradas (size=0)':<40} | {len(closed_zero):>20} |")
    print("-" * 70)
    print()
    print("  CONCLUSIONES")
    print("-" * 70)
    if n_sells == 0:
        print("  * Solo compra y espera cierre: NO hay ventas (SELL) en la actividad.")
        print("  * Estrategia: hold to resolution (redimir cuando resuelve).")
    else:
        pct_sell = 100 * n_sells / (n_buys + n_sells) if (n_buys + n_sells) else 0
        print(f"  • Hace SELL: sí ({n_sells} ventas, ~{pct_sell:.0f}% de todos los trades).")
        if avg_sell_price >= 0.95:
            print(f"  * Precio medio venta {avg_sell_price:.2f} -> vende cerca del cierre (ganador ~1$) o toma beneficio alto.")
        else:
            print(f"  * Precio medio venta {avg_sell_price:.2f} -> mezcla de take-profit y cierre.")
        if len(markets_both) > 0:
            print(f"  * En {len(markets_both)} mercado(s) tiene tanto BUY como SELL -> vende antes de cierre o al resolver.")
        if len(markets_only_buy) > 0:
            print(f"  * En {len(markets_only_buy)} mercado(s) solo ha comprado (aun no vende) -> puede estar esperando cierre o no vender.")
    print()
    print("  Trackeo: usar esta misma address en COPY_TRADER_USER_ADDRESSES.")
    print("  La API devuelve actividad por proxy/wallet; leaderboard usa la misma.")
    print("=" * 70)

    # --- Tabla por mercado ESTE MES (para COPY_TRADER_MAX_USD_PER_MARKET) ---
    month_start, month_end = _this_month_range()
    buys_month = [t for t in buys if month_start <= _ts_sec(t) < month_end]
    sells_month = [t for t in sells if month_start <= _ts_sec(t) < month_end]
    month_name = datetime.now(timezone.utc).strftime("%Y-%m")
    print()
    print("-" * 70)
    print(f"  ESTE MES ({month_name}) — USD por mercado (para COPY_TRADER_MAX_USD_PER_MARKET)")
    print("-" * 70)
    # Por mercado: conditionId -> { slug, buy_usd, buy_count, sell_usd, sell_count }
    by_market = defaultdict(lambda: {"slug": "?", "buy_usd": 0.0, "buy_count": 0, "sell_usd": 0.0, "sell_count": 0})
    for t in buys_month:
        cid = t.get("conditionId") or t.get("asset") or "?"
        slug = (t.get("slug") or t.get("title") or "?")[:45]
        usd = float(t.get("usdcSize") or 0)
        if usd == 0 and t.get("size") and t.get("price"):
            usd = float(t.get("size")) * float(t.get("price"))
        by_market[cid]["slug"] = slug
        by_market[cid]["buy_usd"] += usd
        by_market[cid]["buy_count"] += 1
    for t in sells_month:
        cid = t.get("conditionId") or t.get("asset") or "?"
        slug = (t.get("slug") or t.get("title") or "?")[:45]
        usd = float(t.get("usdcSize") or 0)
        if usd == 0 and t.get("size") and t.get("price"):
            usd = float(t.get("size")) * float(t.get("price"))
        by_market[cid]["slug"] = by_market[cid]["slug"] if by_market[cid]["slug"] != "?" else slug
        by_market[cid]["sell_usd"] += usd
        by_market[cid]["sell_count"] += 1
    # Ordenar por USD BUY descendente
    rows = []
    for cid, d in by_market.items():
        total_buy = d["buy_usd"]
        total_sell = d["sell_usd"]
        if total_buy <= 0 and total_sell <= 0:
            continue
        rows.append((d["slug"], d["buy_count"], total_buy, d["sell_count"], total_sell))
    rows.sort(key=lambda x: -x[2])
    print(f"  | {'Slug (mercado)':<42} | {'N BUY':>6} | {'USD BUY':>10} | {'N SELL':>6} | {'USD SELL':>10} |")
    print(f"  | {'-'*42} | {'-'*6} | {'-'*10} | {'-'*6} | {'-'*10} |")
    for slug, n_buy, usd_buy, n_sell, usd_sell in rows[:30]:
        print(f"  | {slug:<42} | {n_buy:>6} | ${usd_buy:>8.2f} | {n_sell:>6} | ${usd_sell:>8.2f} |")
    if len(rows) > 30:
        print(f"  | ... y {len(rows) - 30} mercados mas")
    print("-" * 70)
    if rows:
        max_buy = max(r[2] for r in rows)
        avg_buy = sum(r[2] for r in rows) / len(rows)
        print(f"  Max USD BUY por mercado (este mes): ${max_buy:.2f}")
        print(f"  Promedio USD BUY por mercado:       ${avg_buy:.2f}")
        print("  Sugerencia COPY_TRADER_MAX_USD_PER_MARKET: al menos %.0f$ (max del trader), o %.0f$ (redondeado)." % (max_buy, max(1, round(max_buy))))
    print("=" * 70)


if __name__ == "__main__":
    main()
