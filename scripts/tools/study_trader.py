"""
Estudio de un trader en Polymarket: BUY vs SELL, volumen, tabla por mercado.
Uso: python scripts/tools/study_trader.py <address>
"""
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import httpx

_PROJECT_ROOT = Path(__file__).resolve().parent
while _PROJECT_ROOT.name != "scripts":
    _PROJECT_ROOT = _PROJECT_ROOT.parent
PROJECT_ROOT = str(_PROJECT_ROOT.parent)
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
    ts = t.get("timestamp") or t.get("createdAt") or 0
    if ts > 1e12:
        ts = ts / 1000.0
    return int(ts)


def _is_yes_up(t: dict) -> bool | None:
    """True = Yes/Up, False = No/Down, None = no se puede inferir."""
    out = t.get("outcome")
    if isinstance(out, str):
        u = out.upper()
        if u in ("YES", "UP", "LONG", "TRUE", "1"):
            return True
        if u in ("NO", "DOWN", "SHORT", "FALSE", "0"):
            return False
    idx = t.get("outcomeIndex")
    if idx is not None:
        return int(idx) == 0  # convención: 0 = Yes/Up
    title = (t.get("title") or t.get("slug") or "")
    if " up " in title.lower() or title.lower().endswith(" up") or "up or down" in title.lower() and "down" not in title[:20]:
        return True
    if " down " in title.lower() or title.lower().endswith(" down"):
        return False
    return None


def _this_month_range() -> tuple[int, int]:
    now = datetime.now(timezone.utc)
    start = datetime(now.year, now.month, 1, tzinfo=timezone.utc).timestamp()
    if now.month == 12:
        end = datetime(now.year + 1, 1, 1, tzinfo=timezone.utc).timestamp()
    else:
        end = datetime(now.year, now.month + 1, 1, tzinfo=timezone.utc).timestamp()
    return int(start), int(end)


def main():
    if len(sys.argv) < 2:
        print("Uso: python scripts/tools/study_trader.py <address>")
        print("Ejemplo: python scripts/tools/study_trader.py 0x594edb9112f526fa6a80b8f858a6379c8a2c1c11")
        sys.exit(1)
    user = sys.argv[1].strip()
    if not user.startswith("0x"):
        user = "0x" + user

    print(f"\nCargando actividad y posiciones para {user[:10]}...{user[-6:]}\n")
    buys, sells = fetch_all_trades(user)
    positions = fetch_positions(user)

    total_buy_usd = sum(float(t.get("usdcSize") or 0) for t in buys)
    total_sell_usd = sum(float(t.get("usdcSize") or 0) for t in sells)
    n_buys = len(buys)
    n_sells = len(sells)

    # Cantidad Yes/Up vs No/Down en la misma apuesta (por lado)
    buys_yes_up = sum(1 for t in buys if _is_yes_up(t) is True)
    buys_no_down = sum(1 for t in buys if _is_yes_up(t) is False)
    buys_side_unknown = n_buys - buys_yes_up - buys_no_down
    sells_yes_up = sum(1 for t in sells if _is_yes_up(t) is True)
    sells_no_down = sum(1 for t in sells if _is_yes_up(t) is False)
    sells_side_unknown = n_sells - sells_yes_up - sells_no_down

    cid_buy = set(t.get("conditionId") for t in buys if t.get("conditionId"))
    cid_sell = set(t.get("conditionId") for t in sells if t.get("conditionId"))
    markets_both = cid_buy & cid_sell
    markets_only_buy = cid_buy - cid_sell
    markets_buy = set((t.get("conditionId"), t.get("slug") or t.get("title") or "?") for t in buys)
    markets_sell = set((t.get("conditionId"), t.get("slug") or t.get("title") or "?") for t in sells)

    open_pos = [p for p in positions if float(p.get("size") or 0) > 0 and not p.get("redeemable")]
    closed_redeemable = [p for p in positions if float(p.get("size") or 0) > 0 and p.get("redeemable")]
    closed_zero = [p for p in positions if float(p.get("size") or 0) == 0]

    sell_prices = [float(t.get("price") or 0) for t in sells if t.get("price")]
    avg_sell_price = sum(sell_prices) / len(sell_prices) if sell_prices else 0

    pseudonym = (buys[0].get("pseudonym") or sells[0].get("pseudonym") if (buys or sells) else "") or "—"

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
    print("  LADO DE LA APUESTA (Yes/Up vs No/Down)")
    print("-" * 70)
    print(f"  | {'BUY  Yes/Up':<40} | {buys_yes_up:>20} |")
    print(f"  | {'BUY  No/Down':<40} | {buys_no_down:>20} |")
    if buys_side_unknown:
        print(f"  | {'BUY  (lado no identificado)':<40} | {buys_side_unknown:>20} |")
    print(f"  | {'SELL Yes/Up':<40} | {sells_yes_up:>20} |")
    print(f"  | {'SELL No/Down':<40} | {sells_no_down:>20} |")
    if sells_side_unknown:
        print(f"  | {'SELL (lado no identificado)':<40} | {sells_side_unknown:>20} |")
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
    # ¿Resuelve más que vender? (mercados donde solo compró = suele esperar resolución; con SELL = vende)
    n_solo_buy = len(markets_only_buy)
    n_con_sell = len(markets_both)
    if n_solo_buy + n_con_sell > 0:
        pct_resuelve = 100 * n_solo_buy / (n_solo_buy + n_con_sell)
        if pct_resuelve >= 60:
            resuelve_veredict = "Sí — en la mayoría de mercados solo compra y no vende (hold to resolution)."
        elif pct_resuelve >= 40:
            resuelve_veredict = "Mixto — parte espera resolución, parte vende antes."
        else:
            resuelve_veredict = "No — en más mercados vende (SELL) que mercados donde solo compró."
        print(f"  • ¿Suele resolver más que vender?  {resuelve_veredict}")
        print(f"    (mercados solo BUY: {n_solo_buy}  |  mercados con SELL: {n_con_sell}  →  ~{pct_resuelve:.0f}% solo compra)")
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
    if buys_yes_up + buys_no_down > 0:
        pct_up = 100 * buys_yes_up / (buys_yes_up + buys_no_down)
        print(f"  • En compras: Yes/Up {buys_yes_up}  |  No/Down {buys_no_down}  (~{pct_up:.0f}% Up).")
    print()
    print("  Trackeo: usar esta misma address en COPY_TRADER_USER_ADDRESSES.")
    print("=" * 70)

    month_start, month_end = _this_month_range()
    buys_month = [t for t in buys if month_start <= _ts_sec(t) < month_end]
    sells_month = [t for t in sells if month_start <= _ts_sec(t) < month_end]
    month_name = datetime.now(timezone.utc).strftime("%Y-%m")
    print()
    print("-" * 70)
    print(f"  ESTE MES ({month_name}) — USD por mercado (para COPY_TRADER_MAX_USD_PER_MARKET)")
    print("-" * 70)
    by_market = defaultdict(lambda: {
        "slug": "?", "buy_usd": 0.0, "buy_count": 0, "buy_up": 0, "buy_dn": 0,
        "sell_usd": 0.0, "sell_count": 0, "sell_up": 0, "sell_dn": 0,
    })
    for t in buys_month:
        cid = t.get("conditionId") or t.get("asset") or "?"
        slug = (t.get("slug") or t.get("title") or "?")[:45]
        usd = float(t.get("usdcSize") or 0)
        if usd == 0 and t.get("size") and t.get("price"):
            usd = float(t.get("size")) * float(t.get("price"))
        by_market[cid]["slug"] = slug
        by_market[cid]["buy_usd"] += usd
        by_market[cid]["buy_count"] += 1
        side = _is_yes_up(t)
        if side is True:
            by_market[cid]["buy_up"] += 1
        elif side is False:
            by_market[cid]["buy_dn"] += 1
    for t in sells_month:
        cid = t.get("conditionId") or t.get("asset") or "?"
        slug = (t.get("slug") or t.get("title") or "?")[:45]
        usd = float(t.get("usdcSize") or 0)
        if usd == 0 and t.get("size") and t.get("price"):
            usd = float(t.get("size")) * float(t.get("price"))
        by_market[cid]["slug"] = by_market[cid]["slug"] if by_market[cid]["slug"] != "?" else slug
        by_market[cid]["sell_usd"] += usd
        by_market[cid]["sell_count"] += 1
        side = _is_yes_up(t)
        if side is True:
            by_market[cid]["sell_up"] += 1
        elif side is False:
            by_market[cid]["sell_dn"] += 1
    rows = []
    for cid, d in by_market.items():
        total_buy = d["buy_usd"]
        total_sell = d["sell_usd"]
        if total_buy <= 0 and total_sell <= 0:
            continue
        rows.append((
            d["slug"], d["buy_count"], total_buy, d["buy_up"], d["buy_dn"],
            d["sell_count"], total_sell, d["sell_up"], d["sell_dn"],
        ))
    rows.sort(key=lambda x: -x[2])
    print(f"  | {'Slug (mercado)':<36} | {'BUY':>6} | {'Up':>3} | {'Dn':>3} | {'USD':>8} | {'SELL':>5} | {'Up':>3} | {'Dn':>3} | {'USD':>8} |")
    print(f"  | {'-'*36} | {'-'*6} | {'-'*3} | {'-'*3} | {'-'*8} | {'-'*5} | {'-'*3} | {'-'*3} | {'-'*8} |")
    for r in rows[:30]:
        slug, n_buy, usd_buy, buy_up, buy_dn, n_sell, usd_sell, sell_up, sell_dn = r
        print(f"  | {slug:<36} | {n_buy:>6} | {buy_up:>3} | {buy_dn:>3} | ${usd_buy:>6.2f} | {n_sell:>5} | {sell_up:>3} | {sell_dn:>3} | ${usd_sell:>6.2f} |")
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
