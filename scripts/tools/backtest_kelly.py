"""
Backtest Monte Carlo - place_45 & copy_trader @ Polymarket BTC 15m/5m
======================================================================
Descarga mercados BTC 15m resueltos desde la Gamma API de Polymarket.
Incluye el modelo de fees REAL de Polymarket (enero 2026):
  - Taker fee en mercados 15m/5m: formula cuadratica, max 1.56% en 0.50
  - Maker rebate: 20% del fee recaudado (distribuido diariamente)
  - place_45 = MAKER (ordenes limit) -> sin taker fee + rebate
  - copy_trader = TAKER (cruza el spread) -> paga fee completo

Estima p_both_fill por mercado usando el volumen historico.
Corre 10.000 simulaciones Monte Carlo con re-muestreo de caminos.

Uso
---
    python scripts/backtest_kelly.py
    python scripts/backtest_kelly.py --days 30 --sims 10000 --kelly 0.11
    python scripts/backtest_kelly.py --mode taker   # simular copy_trader
    python scripts/backtest_kelly.py --fill-both 0.85  # forzar fill rate

Modos:
  --mode maker   place_45: ordenes limit, sin taker fee, con rebate [default]
  --mode taker   copy_trader: cruza spread, paga 1.53% fee @ 0.45
"""

import argparse
import csv
import io
import json
import math
import os
import random
import statistics
import sys
import time
from datetime import datetime, timezone

import httpx

# Forzar UTF-8 en stdout (necesario en Windows con cp1252/cp850)
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# ÔöÇÔöÇ Constantes ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ
GAMMA_URL    = "https://gamma-api.polymarket.com"
REF_15M      = 1771268400    # epoch ancla (multiplo de 900 s)
HTTP_TIMEOUT = 8.0

# ÔöÇÔöÇ Fees Polymarket (doc oficial, enero 2026) ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ
# Formula: fee = C * FEE_RATE * (p * (1-p))^FEE_EXP
# Mercados 15m y 5m crypto
POLY_FEE_RATE       = 0.25    # fee rate para 15m/5m crypto
POLY_FEE_EXP        = 2.0     # exponente cuadratico
MAKER_REBATE_FRAC   = 0.20    # 20% del fee va al maker
# Al hacer bail-out (SELL) somos taker: Polymarket cobra ~1.1% a precio ~0.30 (feb 2026)
TAKER_FEE_AT_BAIL   = 0.011

# ÔöÇÔöÇ Colores ANSI ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ
G   = "\033[32m"   # verde
R   = "\033[31m"   # rojo
Y   = "\033[33m"   # amarillo
B   = "\033[1m"    # negrita
C   = "\033[36m"   # cyan
M   = "\033[35m"   # magenta
DIM = "\033[2m"
X   = "\033[0m"    # reset


# ÔöÇÔöÇ Helpers de fees ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

def poly_taker_fee_rate(price: float) -> float:
    """Tasa efectiva de taker fee (fraccion, no %) al precio dado."""
    return POLY_FEE_RATE * (price * (1.0 - price)) ** POLY_FEE_EXP


def poly_maker_rebate_rate(price: float) -> float:
    """Tasa efectiva de maker rebate = 20% del taker fee."""
    return poly_taker_fee_rate(price) * MAKER_REBATE_FRAC


# ÔöÇÔöÇ Helpers de pantalla ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

def _sep(ch: str = "-", w: int = 64) -> str:
    return ch * w


def _bar(value: float, total: float, width: int = 22, fill: str = "#") -> str:
    if total <= 0:
        return "." * width
    filled = max(0, min(width, int(round(value / total * width))))
    return fill * filled + "." * (width - filled)


def print_header(mode: str):
    tag = "MAKER (place_45)" if mode == "maker" else "TAKER (copy_trader)"
    print()
    print(B + C + "+" + "=" * 64 + "+" + X)
    print(B + C + "|" + X + B + f"  BACKTEST MONTE CARLO - {tag}".center(64) + C + "|" + X)
    print(B + C + "|" + X + DIM + "  Polymarket BTC 15m  |  Fees reales  |  Monte Carlo 10k paths".center(64) + C + "|" + X)
    print(B + C + "+" + "=" * 64 + "+" + X)
    print()


def print_section(title: str):
    print()
    print(B + Y + f"  {title}" + X)
    print(DIM + "  " + _sep() + X)


def print_kv(key: str, value: str, color: str = ""):
    print(f"  {DIM}{key:<38}{X}  {color}{value}{X}")


def print_histogram(data: list, buckets: int = 8, label: str = "") -> None:
    if not data:
        return
    lo, hi = min(data), max(data)
    span = hi - lo if hi > lo else 1.0
    counts = [0] * buckets
    for v in data:
        idx = min(buckets - 1, int((v - lo) / span * buckets))
        counts[idx] += 1
    mx = max(counts) or 1
    print(f"\n  {DIM}{label}{X}")
    for i, cnt in enumerate(counts):
        blo = lo + span * i / buckets
        bhi = lo + span * (i + 1) / buckets
        bar = _bar(cnt, mx, width=22)
        pct = cnt / len(data) * 100
        print(f"  {blo:+7.1f}% - {bhi:+7.1f}%  {C}{bar}{X}  {pct:4.1f}% ({cnt})")


# ÔöÇÔöÇ Gamma API ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

def _slug_timestamps_past(days: int, interval_s: int = 900) -> list:
    now    = int(time.time())
    cutoff = now - days * 86400
    ts     = REF_15M
    while ts < cutoff:
        ts += interval_s
    result = []
    while ts <= now - interval_s:
        result.append(ts)
        ts += interval_s
    return result


def _fetch_event(slug: str, client: httpx.Client) -> dict | None:
    try:
        r = client.get(f"{GAMMA_URL}/events", params={"slug": slug}, timeout=HTTP_TIMEOUT)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        data = r.json()
        if not data:
            return None
        return data[0]["markets"][0]
    except Exception:
        return None


def _estimate_p_both_fill(volume_usd: float, base_fill: float | None = None) -> float:
    """
    Estima la probabilidad de que AMBAS legs (UP y DN) se ejecuten
    a 0.45 durante el mercado, basandose en el volumen negociado.

    Logica: mayor volumen = mas liquidez = mas oscilacion de precio =
    mayor probabilidad de que ambos lados toquen 0.45 en los 15 min.

    Valores calibrados empiricamente para mercados BTC 15m en Polymarket:
      - volume > $100K: mercados muy activos -> fill rate ~90%
      - volume $20K-100K: mercados activos  -> fill rate ~82%
      - volume $5K-20K:  mercados medios   -> fill rate ~72%
      - volume < $5K:    mercados poco liq. -> fill rate ~55%
    """
    if base_fill is not None:
        return base_fill
    if volume_usd >= 100_000:
        return 0.90
    elif volume_usd >= 20_000:
        return 0.82
    elif volume_usd >= 5_000:
        return 0.72
    else:
        return 0.55


def _estimate_p_both_fill_5m(volume_usd: float, base_fill: float | None = None) -> float:
    """
    Misma logica que _estimate_p_both_fill pero para ventana 5m: menos tiempo
    para que ambos lados toquen 0.45 -> fill rate empiricamente mas bajo.
    Recalibrar con analyse_dataset sobre CSV 5m (14+ dias) y --fill-both si hace falta.
    """
    if base_fill is not None:
        return base_fill
    if volume_usd >= 100_000:
        return 0.70
    elif volume_usd >= 20_000:
        return 0.58
    elif volume_usd >= 5_000:
        return 0.48
    else:
        return 0.38


def load_markets_from_csv(csv_path: str) -> list:
    """
    Carga mercados desde un CSV generado por download_dataset.py.
    Devuelve lista de dicts con: slug, ts, up_won, op, volume_usd (mismo formato que fetch_resolved_markets).
    """
    path = os.path.abspath(csv_path)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"CSV no encontrado: {path}")
    markets = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                ts = int(row.get("ts_start", 0))
                up_won = row.get("up_won", "False").strip().lower() in ("true", "1", "yes")
                vol = float(row.get("volume_usd", 0) or 0)
                slug = row.get("slug", f"btc-updown-15m-{ts}")
            except (ValueError, KeyError):
                continue
            op = [1.0, 0.0] if up_won else [0.0, 1.0]
            markets.append({"slug": slug, "ts": ts, "up_won": up_won, "op": op, "volume_usd": vol})
    return markets


def fetch_resolved_markets(days: int, quiet: bool = False, interval: str = "15m") -> list:
    """
    Descarga todos los mercados BTC resueltos de los ultimos N dias.
    Devuelve lista de dicts con: slug, ts, up_won, outcome_prices, volume_usd.
    """
    interval_s = 300 if interval == "5m" else 900
    slugs = _slug_timestamps_past(days, interval_s)
    total = len(slugs)
    slug_prefix = f"btc-updown-{interval}"
    if not quiet:
        print(f"\n{B}Descargando mercados BTC {interval} resueltos (ultimos {days} dias)...{X}")
        print(f"Slugs a consultar: {total}  ({total * interval_s // 3600:.0f}h de historia)")
        print(DIM + "(puede tardar 30-120 s)" + X)

    results   = []
    not_found = 0
    errors    = 0
    bar_step  = max(1, total // 40)

    with httpx.Client(timeout=HTTP_TIMEOUT) as client:
        for i, ts in enumerate(slugs):
            if not quiet and i % bar_step == 0:
                pct = i / total * 100
                bar = _bar(i, total)
                print(f"\r  [{bar}] {pct:4.0f}%  found={len(results)}  nf={not_found}",
                      end="", flush=True)

            slug = f"{slug_prefix}-{ts}"
            mkt  = _fetch_event(slug, client)

            if mkt is None:
                not_found += 1
                continue

            closed             = mkt.get("closed", False)
            outcome_prices_raw = mkt.get("outcomePrices")
            if not closed or outcome_prices_raw is None:
                not_found += 1
                continue

            try:
                if isinstance(outcome_prices_raw, str):
                    outcome_prices_raw = json.loads(outcome_prices_raw)
                op = [float(p) for p in outcome_prices_raw]
            except (TypeError, ValueError, json.JSONDecodeError):
                errors += 1
                continue

            if len(op) < 2:
                errors += 1
                continue

            volume_usd = float(mkt.get("volumeNum") or mkt.get("volume") or 0)

            results.append({
                "slug"       : slug,
                "ts"         : ts,
                "up_won"     : op[0] > 0.5,
                "op"         : op,
                "volume_usd" : volume_usd,
            })

    if not quiet:
        print(f"\r  [{'#' * 40}] 100%  found={len(results)}  nf={not_found}   ")
        print()

    return results


# ÔöÇÔöÇ Modelo de retornos con fees ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

def roi_for_trade(
    outcome    : str,          # "both", "win", "lose", "none"
    entry_price: float,
    mode       : str,          # "maker" | "taker"
    bail_price : float = 0.0,  # 0 = sin bail-out; 0.72 = mecanismo real place_45
) -> float:
    """
    Calcula el ROI neto de un trade en place_45/copy_trader,
    incluyendo fees, rebates de Polymarket y el mecanismo BAIL_PRICE.

    BAIL_PRICE (e.g. 0.72): cuando una sola leg se rellena y el mercado
    se mueve en contra, el bot ejecuta una venta de emergencia al precio
    opuesto. Si la lado ganador llega a 0.72, el lado perdedor vale ~0.28
    (ya que UP+DN ~ 1.00). El bot vende el lado perdedor a ~0.28 ÔåÆ perdida
    maxima ~-38% en vez de -100% si el mercado resuelve en contra.

    Maker (place_45):
      - No paga taker fee (orden limit en el libro)
      - Recibe rebate diario = 20% del taker fee generado
    Taker (copy_trader):
      - Paga taker fee sobre el valor del trade
    """
    fee_rate    = poly_taker_fee_rate(entry_price)
    rebate_rate = poly_maker_rebate_rate(entry_price)

    if mode == "maker":
        effective_cost = entry_price * (1.0 - rebate_rate)
    else:
        effective_cost = entry_price * (1.0 + fee_rate)

    if outcome == "both":
        total_cost   = 2 * effective_cost
        total_payout = 1.0
        return (total_payout - total_cost) / total_cost

    elif outcome == "win":
        return (1.0 - effective_cost) / effective_cost

    elif outcome == "lose":
        if bail_price > entry_price:
            # Bail-out: SELL al bid -> somos taker (fee desde feb 2026)
            # Recuperacion neta = (1-bail)*0.95 por slippage, luego *(1 - taker_fee)
            sell_price_gross = (1.0 - bail_price) * 0.95
            sell_price_net   = sell_price_gross * (1.0 - TAKER_FEE_AT_BAIL)
            return (sell_price_net - effective_cost) / effective_cost
        else:
            # Sin bail-out: el mercado resuelve y la leg perdedora vale 0
            return (0.0 - effective_cost) / effective_cost

    else:  # "none"
        return 0.0


def build_return_series(
    markets      : list,
    entry_price  : float,
    mode         : str,
    rng          : random.Random,
    forced_fill  : float | None = None,
    bail_price   : float = 0.0,
    use_5m_fill  : bool = False,
) -> list:
    """
    Por cada mercado resuelto, simula el retorno de la estrategia.
    Usa el volumen del mercado para estimar p_both_fill si forced_fill=None.
    use_5m_fill: usar curva 5m (mas baja) para ventanas de 5 min.
    """
    roi_both = roi_for_trade("both", entry_price, mode, bail_price)
    roi_win  = roi_for_trade("win",  entry_price, mode, bail_price)
    roi_lose = roi_for_trade("lose", entry_price, mode, bail_price)

    est = _estimate_p_both_fill_5m if use_5m_fill else _estimate_p_both_fill
    returns = []
    for mkt in markets:
        p_both = est(mkt["volume_usd"], forced_fill)
        p_one  = max(0.0, min(0.95 - p_both, (1.0 - p_both) * 0.70))
        # p_none = 1 - p_both - p_one

        r = rng.random()
        if r < p_both:
            returns.append(roi_both)
        elif r < p_both + p_one:
            returns.append(roi_win if rng.random() < 0.5 else roi_lose)
        else:
            returns.append(0.0)

    return returns


# ÔöÇÔöÇ Monte Carlo ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

def monte_carlo(
    returns : list,
    kelly_f : float,
    n_sims  : int,
    rng     : random.Random,
) -> dict:
    """Bootstrap path-resampling Monte Carlo."""
    n = len(returns)
    if n == 0 or kelly_f <= 0:
        return {}

    mean_ret = statistics.mean(returns)
    std_ret  = statistics.stdev(returns) if n > 1 else 0.0
    cv_edge  = (std_ret / abs(mean_ret)) if abs(mean_ret) > 1e-9 else float("inf")

    drawdowns  = []
    finals     = []
    min_equities = []

    for _ in range(n_sims):
        path   = [rng.choice(returns) for _ in range(n)]
        equity = 1.0
        peak   = 1.0
        max_dd = 0.0
        min_eq = 1.0
        for r in path:
            equity = max(0.0001, equity * (1.0 + kelly_f * r))
            if equity > peak:
                peak = equity
            dd = (peak - equity) / peak
            if dd > max_dd:
                max_dd = dd
            if equity < min_eq:
                min_eq = equity
        drawdowns.append(max_dd * 100)
        finals.append(equity)
        min_equities.append(min_eq)

    drawdowns.sort()
    finals.sort()
    n_d = len(drawdowns)

    # Probabilidad de ruina: fracci├│n de paths donde el equity cay├│ por debajo del umbral
    p_ruin_50 = sum(1 for m in min_equities if m < 0.50) / n_sims  # cay├│ a < 50% del capital inicial
    p_ruin_20 = sum(1 for m in min_equities if m < 0.20) / n_sims  # cay├│ a < 20%
    p_ruin_10 = sum(1 for m in min_equities if m < 0.10) / n_sims  # cay├│ a < 10% (ruina pr├íctica)

    return {
        "drawdowns_pct" : drawdowns,
        "finals"        : finals,
        "cv_edge"       : cv_edge,
        "mean_ret"      : mean_ret,
        "std_ret"       : std_ret,
        "p50_dd"        : drawdowns[n_d // 2],
        "p90_dd"        : drawdowns[int(n_d * 0.90)],
        "p95_dd"        : drawdowns[int(n_d * 0.95)],
        "p99_dd"        : drawdowns[int(n_d * 0.99)],
        "p05_eq"        : finals[int(n_d * 0.05)],
        "p50_eq"        : finals[n_d // 2],
        "p_ruin_50"     : p_ruin_50,
        "p_ruin_20"     : p_ruin_20,
        "p_ruin_10"     : p_ruin_10,
    }


# ÔöÇÔöÇ Grid search Kelly optimo ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

def grid_search_kelly(
    returns    : list,
    n_sims     : int,
    rng        : random.Random,
    dd_limit   : float = 20.0,
    max_kelly  : float = 0.30,
) -> tuple:
    """
    Busca el Kelly maximo que mantiene P95 drawdown < dd_limit.
    Devuelve (f_safe, f_growth, grid_results).
    """
    steps       = [round(0.01 * i, 3) for i in range(1, int(max_kelly * 100) + 1)]
    grid        = {}
    f_safe      = None
    f_growth    = None
    best_p50_eq = -1.0

    for frac in steps:
        mc = monte_carlo(returns, frac, n_sims, rng)
        if not mc:
            continue
        grid[frac] = mc
        if mc["p50_eq"] > best_p50_eq:
            best_p50_eq = mc["p50_eq"]
            f_growth    = frac
        if mc["p95_dd"] < dd_limit:
            f_safe = frac

    return f_safe, f_growth, grid


# ÔöÇÔöÇ CLI ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

def parse_args():
    p = argparse.ArgumentParser(
        description="Backtest Monte Carlo place_45 / copy_trader @ Polymarket BTC 15m",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("--days",       type=int,   default=30,    help="Dias de historia")
    p.add_argument("--interval",   type=str,   default="15m",
                   choices=["5m", "15m"],
                   help="Intervalo de mercado: 15m (place_45) o 5m (place_45_5m)")
    p.add_argument("--price",      type=float, default=0.45,  help="Precio de entrada")
    p.add_argument("--mode",       type=str,   default="maker",
                   choices=["maker", "taker"],                 help="maker=place_45, taker=copy_trader")
    p.add_argument("--fill-both",  type=float, default=None,  help="Forzar P(ambas llenas). Por defecto: auto desde volumen")
    p.add_argument("--sims",       type=int,   default=10000, help="Simulaciones Monte Carlo")
    p.add_argument("--kelly",      type=float, default=None,  help="Kelly actual en .env para comparar (e.g. 0.11)")
    p.add_argument("--dd-limit",   type=float, default=20.0,  help="Limite P95 drawdown para Kelly seguro (%%)")
    p.add_argument("--bail-price", type=float, default=0.68,
                   help="BAIL_PRICE del bot: cuando el lado ganador toca este precio, "
                        "el bot vende el lado perdedor al precio opuesto. "
                        "0 = desactivado (modelo usa -100%% en single-leg lose). "
                        "Default: 0.68 (igual que place_45.py)")
    p.add_argument("--seed",       type=int,   default=42,    help="Semilla RNG")
    p.add_argument("--quiet",      action="store_true",        help="Sin barra de progreso")
    p.add_argument("--csv",        type=str,   default=None,
                   help="Ruta a CSV de download_dataset (ej. data/dataset_5m_90days.csv). Ignora --days.")
    return p.parse_args()


# ÔöÇÔöÇ Main ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ

def main():
    args = parse_args()
    rng  = random.Random(args.seed)

    print_header(args.mode)

    # ÔöÇÔöÇ 1. Descargar datos ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ
    is_5m = args.interval == "5m"
    if args.csv:
        markets = load_markets_from_csv(args.csv)
        if "5m" in args.csv:
            is_5m = True
        if not args.quiet:
            print(f"\n{B}Cargado desde CSV: {args.csv}  ({len(markets)} mercados)  [curva fill 5m: {is_5m}]{X}\n")
    else:
        markets = fetch_resolved_markets(args.days, quiet=args.quiet, interval=args.interval)

    if len(markets) < 10:
        print(f"{R}Pocos mercados ({len(markets)}). Aumenta --days o usa --csv con dataset 14+ dias.{X}")
        sys.exit(1)

    # ÔöÇÔöÇ 2. Datos historicos ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ
    print_section("1. DATOS HISTORICOS (" + ("CSV" if args.csv else "Gamma API") + ")")

    n_total  = len(markets)
    n_up_won = sum(1 for m in markets if m["up_won"])
    n_dn_won = n_total - n_up_won
    pct_up   = n_up_won / n_total * 100

    oldest_dt = datetime.fromtimestamp(min(m["ts"] for m in markets), timezone.utc).strftime("%Y-%m-%d %H:%M")
    newest_dt = datetime.fromtimestamp(max(m["ts"] for m in markets), timezone.utc).strftime("%Y-%m-%d %H:%M")

    volumes = [m["volume_usd"] for m in markets if m["volume_usd"] > 0]
    vol_med = statistics.median(volumes) if volumes else 0
    vol_avg = statistics.mean(volumes) if volumes else 0
    vol_min = min(volumes) if volumes else 0
    vol_max = max(volumes) if volumes else 0

    print_kv("Periodo analizado",        f"{oldest_dt}  ->  {newest_dt}")
    print_kv("Mercados resueltos",        str(n_total))
    print_kv("UP gano / DN gano",         f"{n_up_won} ({pct_up:.1f}%)  /  {n_dn_won} ({100-pct_up:.1f}%)")
    dev50 = abs(pct_up - 50.0)
    col50 = G if dev50 < 3 else (Y if dev50 < 8 else R)
    print_kv("Desviacion de 50/50",       f"{col50}{dev50:.1f}%{X}  (ideal = 0%, mercado sin sesgo)")
    print_kv("Volumen mediano por mercado", f"${vol_med:,.0f}")
    print_kv("Volumen promedio",           f"${vol_avg:,.0f}  (min ${vol_min:,.0f}  max ${vol_max:,.0f})")

    # p_both_fill promedio: forzado, o estimado con curva 15m/5m segun intervalo
    if args.fill_both is not None:
        avg_fill = args.fill_both
        fill_src = f"forzado por --fill-both"
    else:
        est_fill = _estimate_p_both_fill_5m if is_5m else _estimate_p_both_fill
        fills = [est_fill(m["volume_usd"]) for m in markets]
        avg_fill = statistics.mean(fills)
        fill_src = "estimado desde volumen (curva 5m)" if is_5m else "estimado desde volumen por mercado"
    avg_one  = max(0.0, (1.0 - avg_fill) * 0.70)
    avg_none = max(0.0, 1.0 - avg_fill - avg_one)
    print_kv("P(ambas legs llenas) promedio", f"{avg_fill:.1%}  [{fill_src}]")

    # ÔöÇÔöÇ 3. Estructura de fees ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ
    print_section("2. FEES POLYMARKET (mercados 15m/5m, enero 2026)")

    p     = args.price
    tf    = poly_taker_fee_rate(p)
    rb    = poly_maker_rebate_rate(p)

    bp = args.bail_price
    roi_both_maker = roi_for_trade("both", p, "maker", bp)
    roi_win_maker  = roi_for_trade("win",  p, "maker", bp)
    roi_lose_maker = roi_for_trade("lose", p, "maker", bp)

    roi_both_taker = roi_for_trade("both", p, "taker", bp)
    roi_win_taker  = roi_for_trade("win",  p, "taker", bp)
    roi_lose_taker = roi_for_trade("lose", p, "taker", bp)

    bail_lose_roi = roi_for_trade("lose", p, "maker", bp)
    bail_desc = (f"activado @ {bp:.2f} (vende a ~{(1-bp)*0.95:.2f}) ÔåÆ perdida max {bail_lose_roi*100:.1f}%"
                 if bp > p else "desactivado (-100% si single-leg pierde)")
    print_kv("Precio de entrada",               f"${p:.2f}")
    print_kv("Taker fee @ 0.45 (formula poly)", f"{tf*100:.3f}%  (= 0.25 * (0.45*0.55)^2)")
    print_kv("Maker rebate (20% del fee)",       f"{rb*100:.3f}%  (pagado diariamente en USDC)")
    print_kv("BAIL_PRICE",                       bail_desc)
    print()
    w = 26
    print(f"  {DIM}{'Escenario':<22}  {'MAKER (place_45)':>{w}}  {'TAKER (copy_trader)':>{w}}{X}")
    print(f"  {_sep('-', 74)}")
    def _row(label, r_m, r_t):
        cm = G if r_m > 0 else R
        ct = G if r_t > 0 else R
        print(f"  {label:<22}  {cm}{r_m*100:>+{w}.3f}%{X}  {ct}{r_t*100:>+{w}.3f}%{X}")

    _row("Ambas llenas (par)",  roi_both_maker, roi_both_taker)
    _row("Una llena (gana)",    roi_win_maker,  roi_win_taker)
    _row("Una llena (pierde)",  roi_lose_maker, roi_lose_taker)

    # E[ROI] esperado segun modo
    e_maker = (avg_fill * roi_both_maker
               + avg_one * 0.5 * (roi_win_maker + roi_lose_maker)
               + avg_none * 0.0)
    e_taker = (avg_fill * roi_both_taker
               + avg_one * 0.5 * (roi_win_taker + roi_lose_taker)
               + avg_none * 0.0)

    cur_mode = "maker" if args.mode == "maker" else "taker"
    e_cur = e_maker if cur_mode == "maker" else e_taker
    print()
    print_kv("E[ROI] esperado MAKER",  f"{G}{e_maker*100:+.3f}%{X}  (place_45 con rebate)")
    print_kv("E[ROI] esperado TAKER",  f"{G if e_taker>0 else R}{e_taker*100:+.3f}%{X}  (copy_trader con fee)")
    diff_fee = (roi_both_maker - roi_both_taker) * avg_fill * 100
    print_kv("Ventaja maker vs taker", f"{G}+{diff_fee:.3f}%{X}  por trade (fees + rebate)")

    # ÔöÇÔöÇ 4. Distribucion de retornos ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ
    print_section(f"3. DISTRIBUCION DE RETORNOS ({args.mode.upper()})")

    ret_series = build_return_series(
        markets     = markets,
        entry_price = args.price,
        mode        = args.mode,
        rng         = rng,
        forced_fill = args.fill_both,
        bail_price  = args.bail_price,
        use_5m_fill = is_5m,
    )

    mean_r = statistics.mean(ret_series)
    std_r  = statistics.stdev(ret_series) if len(ret_series) > 1 else 0.0
    cv     = (std_r / abs(mean_r)) if abs(mean_r) > 1e-9 else float("inf")

    print_kv("Trades simulados",    str(len(ret_series)))
    print_kv("Retorno medio/trade", f"{mean_r*100:+.4f}%")
    print_kv("Desv. estandar",      f"{std_r*100:.4f}%")
    cv_col = G if cv < 0.5 else (Y if cv < 2.0 else R)
    print_kv("CV_edge (std/mean)",  f"{cv_col}{cv:.4f}{X}  (bajo = distribucion estable)")

    pct_both = sum(1 for r in ret_series if abs(r - roi_both_maker) < 0.001 or abs(r - roi_both_taker) < 0.001)
    pct_lose = sum(1 for r in ret_series if r < -0.5)
    print_kv("Trades pair (ambas)",  f"{pct_both/len(ret_series)*100:.1f}%  ({pct_both}/{len(ret_series)})")
    print_kv("Trades perdedores",    f"{pct_lose/len(ret_series)*100:.1f}%  ({pct_lose}/{len(ret_series)})")

    ret_pct = [r * 100 for r in ret_series]
    print_histogram(ret_pct, buckets=9, label="Distribucion de retornos por trade (%)")

    # ÔöÇÔöÇ 5. Monte Carlo: grid search ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ
    print_section(f"4. MONTE CARLO  ({args.sims:,} sims  |  grid Kelly 1%-30%  |  limite P95<{args.dd_limit:.0f}%)")

    print(f"\n{DIM}  Ejecutando grid search...{X}", flush=True)
    f_safe, f_growth, grid = grid_search_kelly(
        returns   = ret_series,
        n_sims    = args.sims,
        rng       = rng,
        dd_limit  = args.dd_limit,
        max_kelly = 0.30,
    )

    # ÔöÇÔöÇ 6. Tabla de resultados MC ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ
    print_section(f"5. TABLA MONTE CARLO - Drawdown maximo (P95<{args.dd_limit:.0f}% = zona segura)")

    hdr = f"  {'Kelly':>6}  {'P50 DD':>7}  {'P95 DD':>7}  {'P99 DD':>7}  {'P5 eq':>8}  {'P50 eq':>8}  {'P(ruin<50%)':>12}  {'P(ruin<10%)':>12}  Nota"
    print(hdr)
    print("  " + _sep("-", len(hdr) - 2))

    for frac, mc in grid.items():
        p50 = mc["p50_dd"]
        p95 = mc["p95_dd"]
        p99 = mc["p99_dd"]
        p5e = mc["p05_eq"]
        p50e= mc["p50_eq"]
        pr50 = mc.get("p_ruin_50", 0.0)
        pr10 = mc.get("p_ruin_10", 0.0)

        col    = G if p95 < args.dd_limit else (Y if p95 < args.dd_limit * 1.75 else R)
        cr50   = G if pr50 < 0.05 else (Y if pr50 < 0.20 else R)
        cr10   = G if pr10 < 0.01 else (Y if pr10 < 0.05 else R)
        tags = []
        if f_safe   and abs(frac - f_safe)   < 0.001: tags.append("<-- MAX SAFE")
        if f_growth and abs(frac - f_growth) < 0.001: tags.append("<-- MAX GROWTH")
        if args.kelly and abs(frac - args.kelly) < 0.001: tags.append("<-- TU CONFIG")
        tag = "  ".join(tags)
        print(f"  {frac:>5.1%}  {col}{p50:>6.1f}%  {p95:>6.1f}%  {p99:>6.1f}%{X}  {p5e:>7.3f}x  {p50e:>7.3f}x  "
              f"{cr50}{pr50:>11.1%}{X}  {cr10}{pr10:>11.1%}{X}  {tag}")

    # Histograma del Kelly recomendado
    if f_safe and f_safe in grid:
        rec_mc = grid[f_safe]
        print_histogram(
            rec_mc["drawdowns_pct"],
            buckets=8,
            label=f"Drawdown maximo - Kelly {f_safe:.1%}  (10k paths)"
        )

    # ÔöÇÔöÇ 7. Analisis de sensibilidad fill rate ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ
    print_section("6. SENSIBILIDAD: fill rate vs Kelly seguro")

    fill_scenarios = [
        ("Pesimista  (mercado poco liq.)",  0.55, 0.35),
        ("Conserv.  (liq. media)",          0.72, 0.20),
        ("5m proxy   (dataset ambos>=0.45)", 0.74, 0.19) if args.interval == "5m" else None,
        ("Realista   (BTC 15m activo)",      0.82, 0.13),
        ("Optimista  (muy alta liq.)",       0.90, 0.07),
        ("Ideal      (casi garantizado)",    0.95, 0.04),
    ]
    fill_scenarios = [s for s in fill_scenarios if s is not None]

    print(f"  {'Escenario':<37}  {'fill-both':>9}  {'fill-one':>8}  {'Kelly safe':>10}  {'E[ROI]':>8}")
    print("  " + _sep("-", 80))

    for label, fb, fo in fill_scenarios:
        # Construir serie con estos parametros
        tmp_series = []
        r_b = roi_for_trade("both", args.price, args.mode, args.bail_price)
        r_w = roi_for_trade("win",  args.price, args.mode, args.bail_price)
        r_l = roi_for_trade("lose", args.price, args.mode, args.bail_price)
        fn  = max(0.0, 1.0 - fb - fo)
        e_r = fb * r_b + fo * 0.5 * (r_w + r_l) + fn * 0.0
        tmp_rng = random.Random(args.seed)
        for _ in range(min(500, len(markets))):
            rv = tmp_rng.random()
            if rv < fb:
                tmp_series.append(r_b)
            elif rv < fb + fo:
                tmp_series.append(r_w if tmp_rng.random() < 0.5 else r_l)
            else:
                tmp_series.append(0.0)

        # Quick MC (500 sims)
        tmp_fs, _, tmp_grid = grid_search_kelly(tmp_series, 500, tmp_rng, args.dd_limit, 0.30)
        safe_str = f"{tmp_fs:.1%}" if tmp_fs else "none"
        col_e = G if e_r > 0 else R
        print(f"  {label:<37}  {fb:>8.0%}  {fo:>7.0%}  {safe_str:>10}  {col_e}{e_r*100:>+7.2f}%{X}")

    # ÔöÇÔöÇ 8. Comparacion maker vs taker ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ
    print_section("7. MAKER (place_45) vs TAKER (copy_trader) @ mismo fill rate")

    fb_cmp, fo_cmp = avg_fill, avg_one
    fn_cmp = max(0.0, 1.0 - fb_cmp - fo_cmp)

    for cmp_mode, cmp_label in [("maker", "place_45  (MAKER, rebate)"),
                                  ("taker", "copy_trader (TAKER, fee)")]:
        r_b = roi_for_trade("both", args.price, cmp_mode, args.bail_price)
        r_w = roi_for_trade("win",  args.price, cmp_mode, args.bail_price)
        r_l = roi_for_trade("lose", args.price, cmp_mode, args.bail_price)
        e_r = fb_cmp * r_b + fo_cmp * 0.5 * (r_w + r_l) + fn_cmp * 0.0

        cmp_rng    = random.Random(args.seed)
        cmp_series = []
        for _ in range(len(markets)):
            rv = cmp_rng.random()
            if rv < fb_cmp:
                cmp_series.append(r_b)
            elif rv < fb_cmp + fo_cmp:
                cmp_series.append(r_w if cmp_rng.random() < 0.5 else r_l)
            else:
                cmp_series.append(0.0)

        cmp_fs, cmp_fg, _ = grid_search_kelly(cmp_series, 1000, cmp_rng, args.dd_limit, 0.30)
        col_e = G if e_r > 0 else R
        print(f"\n  {B}{cmp_label}{X}")
        print_kv("  E[ROI]/trade",    f"{col_e}{e_r*100:+.3f}%{X}")
        print_kv("  Kelly max-safe",  f"{B}{G}{cmp_fs:.1%}{X}" if cmp_fs else f"{R}ninguno{X}")
        print_kv("  Kelly max-growth",f"{cmp_fg:.1%}" if cmp_fg else "N/A")

    # ÔöÇÔöÇ 9. Recomendacion final ÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇÔöÇ
    print_section("8. RECOMENDACION FINAL")

    env_key = ("PLACE_45_5M_KELLY_FRACTION" if args.interval == "5m" else "PLACE_45_KELLY_FRACTION") if args.mode == "maker" else "COPY_TRADER_COPY_SIZE"
    env_current = float(os.getenv(env_key, "0.11" if args.mode == "maker" else "5"))

    print_kv("Modo analizado",              f"{B}{args.mode.upper()}{X}  ({'place_45' if args.mode == 'maker' else 'copy_trader'})")
    print_kv("Fill rate promedio",          f"{avg_fill:.1%}  (estimado desde volumen)")
    print_kv("E[ROI] esperado/trade",       f"{G if e_cur>0 else R}{e_cur*100:+.3f}%{X}")
    print_kv("Kelly max-safe (P95<{:.0f}%)".format(args.dd_limit),
                                            f"{B}{G}{f_safe:.3f}  ({f_safe*100:.1f}%){X}" if f_safe else f"{R}ninguno en 1-30%{X}")
    print_kv("Kelly max-growth (MC)",       f"{f_growth:.3f}  ({f_growth*100:.1f}%)" if f_growth else "N/A")
    if args.mode == "maker":
        print_kv("PLACE_45_KELLY_FRACTION",  f"{env_current:.3f}  ({env_current*100:.1f}%)")

    print()
    if f_safe:
        p95_safe  = grid[f_safe]["p95_dd"]
        pr50_safe = grid[f_safe].get("p_ruin_50", 0.0)
        pr10_safe = grid[f_safe].get("p_ruin_10", 0.0)
        cr50 = G if pr50_safe < 0.05 else (Y if pr50_safe < 0.20 else R)
        cr10 = G if pr10_safe < 0.01 else (Y if pr10_safe < 0.05 else R)
        print_kv("P(bankroll < 50% inicial)",
                 f"{cr50}{pr50_safe:.1%}{X}  en alg├║n punto del per├¡odo analizado")
        print_kv("P(bankroll < 10% inicial)",
                 f"{cr10}{pr10_safe:.1%}{X}  (ruina pr├íctica)")
        diff = env_current - f_safe if args.mode == "maker" else 0

        if args.mode == "maker":
            if abs(diff) < 0.01:
                verdict = f"{G}[OK] Tu {env_key}={env_current:.3f} esta bien calibrado (P95 DD={p95_safe:.1f}%).{X}"
            elif diff > 0.01:
                p95_env = grid.get(round(env_current, 2), {}).get("p95_dd", 999)
                verdict = (
                    f"{Y}[!] Con Kelly={env_current:.0%}, P95 drawdown={p95_env:.1f}%.\n"
                    f"     Para P95<{args.dd_limit:.0f}%, usa Kelly={f_safe:.3f}.\n"
                    f"     Con fill-rate={avg_fill:.0%} (promedio historico), el rango seguro es 1-{f_safe:.0%}.{X}"
                )
            else:
                verdict = (
                    f"{C}[i] Podrias subir hasta {f_safe:.3f} ({f_safe*100:.1f}%)"
                    f" sin exceder P95<{args.dd_limit:.0f}%.{X}"
                )
        else:
            verdict = (
                f"{Y}copy_trader es TAKER: paga {tf*100:.2f}% fee por trade.\n"
                f"     Kelly seguro (P95<{args.dd_limit:.0f}%): {f_safe:.1%}.\n"
                f"     Recuerda: copy_trader no usa Kelly directo sino COPY_SIZE (% del trader).{X}"
            )
    else:
        verdict = f"{R}[!] Ningun Kelly en 1-30% produce P95<{args.dd_limit:.0f}% con estos parametros.{X}"
        verdict += f"\n     Prueba con mayor fill-both (--fill-both 0.90) o menor precio de entrada.{X}"

    print(f"  {verdict}")

    print(f"""
  {DIM}-- Notas tecnicas ----------------------------------------------------
  * Fees source: docs.polymarket.com/trading/fees (enero 2026)
    Formula: fee = C * 0.25 * (p*(1-p))^2  |  max 1.56% en p=0.50
  * Maker rebate: 20% de fees recaudados, pago diario en USDC
  * place_45 = MAKER (ordenes limit) -> sin taker fee + rebate diario
  * copy_trader = TAKER (cruza spread) -> paga fee completo
  * p_both_fill estimada desde volumen de mercado (Gamma API)
  * Monte Carlo bootstrap con reemplazo (conservador)
  * Fuente: Gamma API Polymarket btc-updown-15m-*
  ---------------------------------------------------------------------{X}
""")

    if args.mode == "maker" and f_safe:
        print(f"  {B}Linea sugerida para .env:{X}")
        if args.interval == "15m":
            print(f"  {C}PLACE_45_KELLY_FRACTION={f_safe}{X}")
            print(f"  {C}PLACE_45_BAIL_PRICE={args.bail_price}{X}")
        else:
            print(f"  {C}PLACE_45_5M_KELLY_FRACTION={f_safe}{X}")
            print(f"  {C}PLACE_45_5M_BAIL_PRICE={args.bail_price}{X}")
    print()


if __name__ == "__main__":
    main()
