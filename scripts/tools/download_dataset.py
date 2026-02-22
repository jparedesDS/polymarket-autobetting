# -*- coding: utf-8 -*-
"""
Dataset builder ??? Polymarket BTC 5m / 15m + Binance OHLCV
===========================================================
Combina tres fuentes p??blicas (sin API key) para construir el dataset
de calibraci??n de BAIL_BTC_PCT y BAIL_PRICE:

  1. Gamma API  (Polymarket) ??? resoluci??n de cada mercado (UP gan?? / DN gan??)
  2. Binance REST API         ??? velas OHLCV exactas del intervalo del mercado
  3. CLOB prices API          ??? precio ask/bid del token durante la ventana

Dataset resultante (CSV):
  slug, ts_start, ts_end, interval_m,
  btc_open, btc_high, btc_low, btc_close, btc_pct_move,
  up_won, volume_usd,
  clob_ask_max_up, clob_ask_max_dn,   <- max ask que toc?? cada lado
  bail_triggered_068, bail_triggered_072   <- simulaci??n umbral

Uso:
    python scripts/download_dataset.py
    python scripts/download_dataset.py --days 60 --interval 5m
    python scripts/download_dataset.py --days 30 --interval 15m --out data/dataset_15m.csv
    python scripts/download_dataset.py --days 90 --interval both
    python scripts/download_dataset.py --skip-clob   # m??s r??pido, sin precios token
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

# ?????? stdout UTF-8 (Windows) ????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# ?????? Constantes ????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????
GAMMA_URL     = "https://gamma-api.polymarket.com"
CLOB_URL      = "https://clob.polymarket.com"
BINANCE_URL   = "https://api.binance.com/api/v3"
# Ra?z del repo (script en scripts/tools/)
_PROJECT_ROOT = Path(__file__).resolve().parent
while _PROJECT_ROOT.name != "scripts":
    _PROJECT_ROOT = _PROJECT_ROOT.parent
PROJECT_ROOT = str(_PROJECT_ROOT.parent)
DATA_DIR      = os.path.join(PROJECT_ROOT, "data")

REF_15M       = 1771268400   # anchor epoch 15m (multiplo de 900s)
REF_5M        = 1771268400   # mismo anchor; 5m es subconjunto de 15m

HTTP_TIMEOUT  = 10.0
BINANCE_LIMIT = 500          # max velas por request Binance
CLOB_FIDELITY = 60           # resoluci??n precios CLOB: 1 punto por minuto

G = "\033[32m"; R = "\033[31m"; Y = "\033[33m"
B = "\033[1m";  C = "\033[36m"; DIM = "\033[2m"; X = "\033[0m"

os.makedirs(DATA_DIR, exist_ok=True)


# ?????? Helpers ?????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????

def _ts_list(days: int, interval_s: int) -> list[int]:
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


def _slug(ts: int, interval_s: int) -> str:
    tag = "15m" if interval_s == 900 else "5m"
    return f"btc-updown-{tag}-{ts}"


# ?????? Gamma API ??? resoluci??n de mercados ?????????????????????????????????????????????????????????????????????????????????????????????????????????????????????

def fetch_resolved_batch(
    ts_list: list[int],
    interval_s: int,
    client: httpx.Client,
    quiet: bool = False,
) -> list[dict]:
    """Descarga todos los mercados resueltos para la lista de timestamps."""
    results    = []
    not_found  = 0
    bar_step   = max(1, len(ts_list) // 40)

    for i, ts in enumerate(ts_list):
        if not quiet and i % bar_step == 0:
            pct = i / len(ts_list) * 100
            bar = "#" * int(pct / 2.5) + "." * (40 - int(pct / 2.5))
            print(f"\r  Gamma [{bar}] {pct:4.0f}%  ok={len(results)}  nf={not_found}", end="", flush=True)

        slug = _slug(ts, interval_s)
        try:
            r = client.get(f"{GAMMA_URL}/events", params={"slug": slug}, timeout=HTTP_TIMEOUT)
            if r.status_code == 404:
                not_found += 1
                continue
            r.raise_for_status()
            data = r.json()
            if not data:
                not_found += 1
                continue
            mkt = data[0]["markets"][0]
        except Exception:
            not_found += 1
            continue

        closed = mkt.get("closed", False)
        op_raw = mkt.get("outcomePrices")
        if not closed or op_raw is None:
            not_found += 1
            continue

        try:
            if isinstance(op_raw, str):
                op_raw = json.loads(op_raw)
            op = [float(p) for p in op_raw]
        except Exception:
            not_found += 1
            continue

        if len(op) < 2:
            not_found += 1
            continue

        up_token = ""
        dn_token = ""
        tokens   = mkt.get("clobTokenIds") or mkt.get("outcomes", [])
        if isinstance(tokens, str):
            try:
                tokens = json.loads(tokens)
            except Exception:
                tokens = []
        if len(tokens) >= 2:
            up_token = str(tokens[0])
            dn_token = str(tokens[1])

        results.append({
            "slug"       : slug,
            "ts_start"   : ts,
            "ts_end"     : ts + interval_s,
            "interval_m" : interval_s // 60,
            "up_won"     : op[0] > 0.5,
            "volume_usd" : float(mkt.get("volumeNum") or mkt.get("volume") or 0),
            "up_token"   : up_token,
            "dn_token"   : dn_token,
        })

    if not quiet:
        print(f"\r  Gamma [{'#'*40}] 100%  ok={len(results)}  nf={not_found}   ")

    return results


# ?????? Binance ??? velas OHLCV ????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????

def fetch_binance_klines(
    ts_start_ms : int,
    ts_end_ms   : int,
    interval    : str,   # "1m", "5m", "15m"
    client      : httpx.Client,
) -> list[dict]:
    """Descarga velas Binance BTCUSDT para el rango dado."""
    params = {
        "symbol"   : "BTCUSDT",
        "interval" : interval,
        "startTime": ts_start_ms,
        "endTime"  : ts_end_ms,
        "limit"    : BINANCE_LIMIT,
    }
    try:
        r = client.get(f"{BINANCE_URL}/klines", params=params, timeout=HTTP_TIMEOUT)
        r.raise_for_status()
        raw = r.json()
        return [
            {
                "open_time" : k[0] // 1000,
                "open"      : float(k[1]),
                "high"      : float(k[2]),
                "low"       : float(k[3]),
                "close"     : float(k[4]),
                "volume"    : float(k[5]),
            }
            for k in raw
        ]
    except Exception:
        return []


def btc_window_stats(
    ts_start  : int,
    ts_end    : int,
    interval_m: int,
    client    : httpx.Client,
) -> dict:
    """
    Devuelve estad??sticas de BTC para la ventana [ts_start, ts_end].
    Usa velas de 1m para m??xima precisi??n del movimiento intra-ventana.
    """
    klines = fetch_binance_klines(
        ts_start * 1000,
        ts_end   * 1000,
        "1m",
        client,
    )
    if not klines:
        return {}

    btc_open  = klines[0]["open"]
    btc_close = klines[-1]["close"]
    btc_high  = max(k["high"] for k in klines)
    btc_low   = min(k["low"]  for k in klines)
    pct_move  = (btc_close - btc_open) / btc_open * 100.0

    # M??ximo movimiento adverso (MFE/MAE para calibraci??n BAIL_BTC_PCT)
    # pct_high: max subida desde apertura; pct_low: max bajada desde apertura
    pct_high  = (btc_high  - btc_open) / btc_open * 100.0
    pct_low   = (btc_low   - btc_open) / btc_open * 100.0

    # Primer momento en que BTC supera X% (minuto de la se??al)
    first_bail_min_03 = None
    first_bail_min_05 = None
    for idx, k in enumerate(klines):
        p = (k["close"] - btc_open) / btc_open * 100.0
        if first_bail_min_03 is None and abs(p) >= 0.3:
            first_bail_min_03 = idx + 1
        if first_bail_min_05 is None and abs(p) >= 0.5:
            first_bail_min_05 = idx + 1

    return {
        "btc_open"             : btc_open,
        "btc_close"            : btc_close,
        "btc_high"             : btc_high,
        "btc_low"              : btc_low,
        "btc_pct_move"         : round(pct_move, 4),
        "btc_pct_high"         : round(pct_high, 4),
        "btc_pct_low"          : round(pct_low,  4),
        "first_min_03pct_move" : first_bail_min_03,   # minuto en que BTC movi?? 0.3%
        "first_min_05pct_move" : first_bail_min_05,   # minuto en que BTC movi?? 0.5%
    }


# ?????? CLOB prices ??? precio ask del token ?????????????????????????????????????????????????????????????????????????????????????????????????????????????????????

CLOB_HTTP_TIMEOUT = 15.0
CLOB_RETRY_SLEEP = [3, 8, 20]  # segundos entre reintentos


def fetch_clob_prices(
    token_id : str,
    ts_start : int,
    ts_end   : int,
    client   : httpx.Client,
) -> list[dict]:
    """
    Descarga el historial de precios de un token CLOB.
    Reintentos en 429/5xx para no petar la descarga entera.
    """
    if not token_id:
        return []
    for attempt in range(len(CLOB_RETRY_SLEEP) + 1):
        try:
            r = client.get(
                f"{CLOB_URL}/prices-history",
                params={
                    "market"  : token_id,
                    "startTs" : ts_start,
                    "endTs"   : ts_end,
                    "fidelity": CLOB_FIDELITY,
                },
                timeout=CLOB_HTTP_TIMEOUT,
            )
            if r.status_code == 429 or r.status_code >= 500:
                if attempt < len(CLOB_RETRY_SLEEP):
                    time.sleep(CLOB_RETRY_SLEEP[attempt])
                    continue
            r.raise_for_status()
            data = r.json()
            history = data.get("history", [])
            return [{"ts": int(p["t"]), "price": float(p["p"])} for p in history if "t" in p and "p" in p]
        except (httpx.HTTPError, httpx.TimeoutException) as e:
            if attempt < len(CLOB_RETRY_SLEEP):
                time.sleep(CLOB_RETRY_SLEEP[attempt])
                continue
            return []
        except Exception:
            return []
    return []


def clob_window_stats(
    up_token : str,
    dn_token : str,
    ts_start : int,
    ts_end   : int,
    client   : httpx.Client,
) -> dict:
    """
    Estad??sticas de precio ask m??ximo de cada token durante la ventana.
    Cr??tico para calibrar BAIL_PRICE: ??cu??nto subi?? el token ganador?
    """
    up_prices = fetch_clob_prices(up_token, ts_start, ts_end, client)
    dn_prices = fetch_clob_prices(dn_token, ts_start, ts_end, client)

    def _max_ask(prices: list[dict]) -> float | None:
        return max((p["price"] for p in prices), default=None)

    def _ask_at_minute(prices: list[dict], minute: int) -> float | None:
        """Precio ask al llegar al minuto N del mercado."""
        target = ts_start + minute * 60
        best   = None
        for p in prices:
            if p["ts"] <= target:
                best = p["price"]
        return best

    up_max = _max_ask(up_prices)
    dn_max = _max_ask(dn_prices)

    # ??El ask del ganador lleg?? a cruzar distintos umbrales?
    def _crossed(prices: list[dict], threshold: float) -> bool:
        return any(p["price"] >= threshold for p in prices)

    up_crossed_068 = _crossed(up_prices, 0.68)
    up_crossed_072 = _crossed(up_prices, 0.72)
    dn_crossed_068 = _crossed(dn_prices, 0.68)
    dn_crossed_072 = _crossed(dn_prices, 0.72)

    return {
        "clob_ask_max_up"      : up_max,
        "clob_ask_max_dn"      : dn_max,
        "up_crossed_068"       : up_crossed_068,
        "up_crossed_072"       : up_crossed_072,
        "dn_crossed_068"       : dn_crossed_068,
        "dn_crossed_072"       : dn_crossed_072,
        # Bail simulado: ??se habr??a disparado el bail?
        "bail_triggered_068"   : up_crossed_068 or dn_crossed_068,
        "bail_triggered_072"   : up_crossed_072 or dn_crossed_072,
        # ??Falso positivo? (bail disparado pero el perdedor recuper?? por encima de 0.40)
        "bail_fp_068"          : (up_crossed_068 or dn_crossed_068) and (up_max is not None and dn_max is not None and float(min(up_max, dn_max)) > 0.40),
        "bail_fp_072"          : (up_crossed_072 or dn_crossed_072) and (up_max is not None and dn_max is not None and float(min(up_max, dn_max)) > 0.40),
    }


# ?????? Builder principal ???????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????

def _write_partial_csv(dataset: list[dict], path: str) -> None:
    """Guarda el dataset actual sin imprimir (para guardado cada N filas en CLOB)."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in dataset:
            writer.writerow({k: row.get(k, "") for k in COLUMNS})


def build_dataset(
    days       : int,
    interval_s : int,
    skip_clob  : bool,
    quiet      : bool,
    partial_save_path : str | None = None,
    partial_save_every: int = 300,
) -> list[dict]:
    tag = "15m" if interval_s == 900 else "5m"
    ts_list = _ts_list(days, interval_s)
    total   = len(ts_list)

    if not quiet:
        print(f"\n{B}{'='*64}{X}")
        print(f"{B}  Dataset BTC {tag} ??? ??ltimos {days} d??as{X}")
        print(f"{B}{'='*64}{X}")
        print(f"\n  Slots a consultar: {total}  ({total * interval_s // 3600:.0f}h de historia)")

    with httpx.Client(timeout=HTTP_TIMEOUT) as gamma_client:
        if not quiet:
            print(f"\n{C}[1/3] Gamma API ??? resoluciones de mercados...{X}")
        markets = fetch_resolved_batch(ts_list, interval_s, gamma_client, quiet)

    if not quiet:
        print(f"      ??? {len(markets)} mercados resueltos encontrados\n")

    if not markets:
        print(f"{R}No se encontraron mercados resueltos. Comprueba conexi??n o reduce --days.{X}")
        return []

    dataset   = []
    n         = len(markets)
    bar_step  = max(1, n // 40)

    with (
        httpx.Client(timeout=HTTP_TIMEOUT) as binance_client,
        httpx.Client(timeout=HTTP_TIMEOUT) as clob_client,
    ):
        if not quiet:
            print(f"{C}[2/3] Binance API ??? OHLCV BTC por ventana...{X}")

        for i, mkt in enumerate(markets):
            if not quiet and i % bar_step == 0:
                pct = i / n * 100
                bar = "#" * int(pct / 2.5) + "." * (40 - int(pct / 2.5))
                print(f"\r  Binance [{bar}] {pct:4.0f}%", end="", flush=True)

            btc = btc_window_stats(
                mkt["ts_start"],
                mkt["ts_end"],
                mkt["interval_m"],
                binance_client,
            )
            row = {**mkt, **btc}

            # Limpiar tokens del dataset final (solo para CLOB, no necesarios en CSV)
            dataset.append(row)

        if not quiet:
            print(f"\r  Binance [{'#'*40}] 100%   ")

        if not skip_clob:
            if not quiet:
                print(f"\n{C}[3/3] CLOB API ??? precios ask/bid por token (timeout {CLOB_HTTP_TIMEOUT}s, reintentos en 429/5xx)...{X}")
            for i, row in enumerate(dataset):
                if not quiet and i % bar_step == 0:
                    pct = i / n * 100
                    bar = "#" * int(pct / 2.5) + "." * (40 - int(pct / 2.5))
                    print(f"\r  CLOB   [{bar}] {pct:4.0f}%", end="", flush=True)
                try:
                    clob = clob_window_stats(
                        row.get("up_token", ""),
                        row.get("dn_token", ""),
                        row["ts_start"],
                        row["ts_end"],
                        clob_client,
                    )
                    row.update(clob)
                except Exception as e:
                    if not quiet and i < 5:
                        print(f"\n  {Y}CLOB row {i} error: {str(e)[:80]}{X}")
                    row.setdefault("clob_ask_max_up", None)
                    row.setdefault("clob_ask_max_dn", None)
                if (i + 1) % 50 == 0 and i > 0:
                    time.sleep(0.3)
                if partial_save_path and (i + 1) % partial_save_every == 0:
                    _write_partial_csv(dataset, partial_save_path)
            if not quiet:
                print(f"\r  CLOB   [{'#'*40}] 100%   ")
            if partial_save_path:
                _write_partial_csv(dataset, partial_save_path)
        else:
            if not quiet:
                print(f"\n{DIM}  [3/3] CLOB omitido (--skip-clob){X}")

    # Limpiar tokens del CSV final
    for row in dataset:
        row.pop("up_token", None)
        row.pop("dn_token", None)

    return dataset


# ?????? An??lisis r??pido del dataset ?????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????

def analyse(dataset: list[dict], interval_tag: str) -> None:
    n = len(dataset)
    if n == 0:
        return

    print(f"\n{B}{'='*64}{X}")
    print(f"{B}  AN??LISIS DATASET ??? BTC {interval_tag}  ({n} mercados){X}")
    print(f"{B}{'='*64}{X}\n")

    # Direcci??n BTC vs resultado
    btc_rows  = [r for r in dataset if "btc_pct_move" in r]
    n_btc     = len(btc_rows)
    if n_btc:
        # ??Cu??ndo BTC sube, gana UP?
        btc_up_up_won = sum(1 for r in btc_rows if r["btc_pct_move"] > 0 and r["up_won"])
        btc_up_total  = sum(1 for r in btc_rows if r["btc_pct_move"] > 0)
        btc_dn_dn_won = sum(1 for r in btc_rows if r["btc_pct_move"] < 0 and not r["up_won"])
        btc_dn_total  = sum(1 for r in btc_rows if r["btc_pct_move"] < 0)

        pct_dir_up = btc_up_up_won / btc_up_total * 100 if btc_up_total else 0
        pct_dir_dn = btc_dn_dn_won / btc_dn_total * 100 if btc_dn_total else 0

        print(f"  {B}Correlaci??n direcci??n BTC ??? resultado mercado:{X}")
        print(f"    BTC??? ??? UP gan??  :  {G}{pct_dir_up:.1f}%{X}  ({btc_up_up_won}/{btc_up_total})")
        print(f"    BTC??? ??? DN gan??  :  {G}{pct_dir_dn:.1f}%{X}  ({btc_dn_dn_won}/{btc_dn_total})")
        print()

    # Calibraci??n BAIL_BTC_PCT ??? ??a qu?? % BTC se predice el resultado?
    print(f"  {B}Calibraci??n BAIL_BTC_PCT (se??al adelantada):{X}")
    thresholds = [0.20, 0.30, 0.35, 0.40, 0.50, 0.60, 0.75, 1.00]
    print(f"  {'Umbral':>8}  {'Triggered':>10}  {'Correct':>9}  {'False+':>7}  {'Precision':>10}")
    print(f"  {'-'*52}")

    for thr in thresholds:
        thr_rows   = [r for r in btc_rows if "btc_pct_high" in r and "btc_pct_low" in r]
        triggered  = [r for r in thr_rows if r["btc_pct_high"] >= thr or abs(r["btc_pct_low"]) >= thr]
        if not triggered:
            continue
        # Correcto: BTC movi?? >= thr% en la direcci??n correcta y ese lado gan??
        correct    = sum(
            1 for r in triggered
            if (r["btc_pct_high"] >= thr and r["up_won"])
            or (abs(r["btc_pct_low"]) >= thr and not r["up_won"])
        )
        false_pos  = len(triggered) - correct
        precision  = correct / len(triggered) * 100 if triggered else 0
        col        = G if precision >= 70 else (Y if precision >= 55 else R)
        print(f"  {thr:>7.2f}%  {len(triggered):>10}  {correct:>9}  {false_pos:>7}  {col}{precision:>9.1f}%{X}")

    # Calibraci??n BAIL_PRICE ??? ??cu??nto sube el token ganador?
    clob_rows = [r for r in dataset if "clob_ask_max_up" in r and r.get("clob_ask_max_up")]
    if clob_rows:
        print(f"\n  {B}Calibraci??n BAIL_PRICE (ask m??ximo del ganador):{X}")
        for threshold in [0.62, 0.65, 0.68, 0.70, 0.72, 0.75, 0.80]:
            def _val(r: dict, key: str) -> float:
                v = r.get(key)
                return float(v) if v is not None else 0.0

            n_cross = sum(
                1 for r in clob_rows
                if (r["up_won"]  and _val(r, "clob_ask_max_up") >= threshold)
                or (not r["up_won"] and _val(r, "clob_ask_max_dn") >= threshold)
            )
            fp = sum(
                1 for r in clob_rows
                if (r["up_won"]  and _val(r, "clob_ask_max_up") >= threshold and _val(r, "clob_ask_max_dn") >= 0.45)
                or (not r["up_won"] and _val(r, "clob_ask_max_dn") >= threshold and _val(r, "clob_ask_max_up") >= 0.45)
            )
            coverage = n_cross / len(clob_rows) * 100
            fp_rate  = fp / n_cross * 100 if n_cross else 0
            col      = G if fp_rate < 10 else (Y if fp_rate < 20 else R)
            print(f"  bail={threshold:.2f}  cruzado={n_cross:>5} ({coverage:4.1f}%)  "
                  f"false+ {col}{fp_rate:4.1f}%{X}")

    # Resumen para .env
    print(f"\n  {B}Valores sugeridos para .env ({interval_tag}):{X}")
    best_bail_btc = None
    best_prec     = 0.0
    for thr in thresholds:
        thr_rows  = [r for r in btc_rows if "btc_pct_high" in r and "btc_pct_low" in r]
        triggered = [r for r in thr_rows if r["btc_pct_high"] >= thr or abs(r["btc_pct_low"]) >= thr]
        if len(triggered) < 10:
            continue
        correct   = sum(
            1 for r in triggered
            if (r["btc_pct_high"] >= thr and r["up_won"])
            or (abs(r["btc_pct_low"]) >= thr and not r["up_won"])
        )
        precision = correct / len(triggered) * 100 if triggered else 0
        if precision > best_prec:
            best_prec     = precision
            best_bail_btc = thr

    env_key = "PLACE_45_BAIL_BTC_PCT" if interval_tag == "15m" else "PLACE_45_5M_BAIL_BTC_PCT"
    if best_bail_btc:
        print(f"  {C}{env_key}={best_bail_btc}  # precision={best_prec:.1f}% en datos hist??ricos{X}")
    else:
        print(f"  {Y}  No hay suficientes datos para recomendar {env_key}{X}")


# ?????? Guardar CSV ?????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????

COLUMNS = [
    "slug", "ts_start", "ts_end", "interval_m", "up_won", "volume_usd",
    "btc_open", "btc_close", "btc_high", "btc_low", "btc_pct_move",
    "btc_pct_high", "btc_pct_low",
    "first_min_03pct_move", "first_min_05pct_move",
    "clob_ask_max_up", "clob_ask_max_dn",
    "up_crossed_068", "up_crossed_072", "dn_crossed_068", "dn_crossed_072",
    "bail_triggered_068", "bail_triggered_072",
    "bail_fp_068", "bail_fp_072",
]


def save_csv(dataset: list[dict], path: str) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in dataset:
            writer.writerow({k: row.get(k, "") for k in COLUMNS})
    print(f"\n  {G}Dataset guardado:{X}  {path}  ({len(dataset)} filas)")


# ?????? CLI ?????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Descarga dataset hist??rico BTC 5m/15m para calibraci??n de BAIL_BTC_PCT y BAIL_PRICE",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("--days",       type=int,   default=30,
                   help="D??as de historia a descargar")
    p.add_argument("--interval",   type=str,   default="both",
                   choices=["5m", "15m", "both"],
                   help="Intervalo de mercado")
    p.add_argument("--out",        type=str,   default=None,
                   help="Ruta CSV de salida (por defecto: data/dataset_<interval>_<days>d.csv)")
    p.add_argument("--skip-clob",  action="store_true",
                   help="Omitir descarga de precios CLOB (m??s r??pido, sin calibraci??n BAIL_PRICE)")
    p.add_argument("--no-analyse", action="store_true",
                   help="Omitir an??lisis al final")
    p.add_argument("--quiet",      action="store_true",
                   help="Sin barras de progreso")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    intervals: list[tuple[str, int]] = []
    if args.interval in ("15m", "both"):
        intervals.append(("15m", 900))
    if args.interval in ("5m", "both"):
        intervals.append(("5m", 300))

    for tag, interval_s in intervals:
        out_path = args.out
        if not out_path:
            out_path = os.path.join(DATA_DIR, f"dataset_{tag}_{args.days}d.csv")
        partial_path = None if args.skip_clob else (out_path + ".partial")
        dataset = build_dataset(
            days                = args.days,
            interval_s          = interval_s,
            skip_clob           = args.skip_clob,
            quiet               = args.quiet,
            partial_save_path   = partial_path,
            partial_save_every  = 300,
        )
        if not dataset:
            continue

        save_csv(dataset, out_path)
        if partial_path and os.path.exists(partial_path):
            try:
                os.remove(partial_path)
            except Exception:
                pass

        if not args.no_analyse:
            analyse(dataset, tag)

    print(f"\n{B}Listo.{X}  Usa el CSV en backtest_kelly.py o en tus propios an??lisis.\n")


if __name__ == "__main__":
    main()
