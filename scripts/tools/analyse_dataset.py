"""
Analiza un CSV de dataset 5m/15m ya generado (sin volver a descargar).
Muestra calibración BAIL_BTC_PCT, BAIL_PRICE y sugiere valores para .env.

Uso:
    python scripts/analyse_dataset.py data/dataset_5m_60d.csv
    python scripts/analyse_dataset.py data/dataset_5m_60d.csv --interval 5m
"""
from __future__ import annotations

import argparse
import csv
import io
import sys
from pathlib import Path

# Salida UTF-8 en Windows (evita AN??LISIS, ??? en consola)
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

G = "\033[32m"
R = "\033[31m"
Y = "\033[33m"
B = "\033[1m"
C = "\033[36m"
X = "\033[0m"


def _float(v, default=None):
    if v is None or v == "":
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _bool(v):
    if v is None or v == "":
        return None
    s = str(v).strip().lower()
    if s in ("true", "1", "yes"):
        return True
    if s in ("false", "0", "no"):
        return False
    return None


def load_dataset(path: str) -> list[dict]:
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            row = {}
            for k, v in r.items():
                if k in ("up_won",):
                    row[k] = _bool(v)
                elif k == "interval_m":
                    vi = _float(v)
                    row[k] = int(vi) if vi is not None and vi == int(vi) else vi
                elif k in (
                    "btc_open", "btc_close", "btc_high", "btc_low", "btc_pct_move",
                    "btc_pct_high", "btc_pct_low", "volume_usd",
                    "clob_ask_max_up", "clob_ask_max_dn",
                ):
                    row[k] = _float(v)
                else:
                    row[k] = v
            if row.get("up_won") is not None:
                rows.append(row)
    return rows


def filter_by_interval(dataset: list[dict], interval_tag: str) -> list[dict]:
    """Filtra por interval_m si existe: 5m -> 5, 15m -> 15."""
    want_m = 5 if interval_tag == "5m" else 15
    if not dataset:
        return dataset
    if _float(dataset[0].get("interval_m")) is None and dataset[0].get("slug"):
        # Inferir por slug
        return [r for r in dataset if f"-{interval_tag}-" in str(r.get("slug", ""))]
    return [r for r in dataset if _float(r.get("interval_m")) == want_m]


def analyse(dataset: list[dict], interval_tag: str) -> None:
    dataset = filter_by_interval(dataset, interval_tag)
    n = len(dataset)
    if n == 0:
        print("  No hay filas validas en el dataset (o ninguna con este intervalo).")
        return

    print(f"\n{B}{'='*64}{X}")
    print(f"{B}  ANALISIS DATASET - BTC {interval_tag}  ({n} mercados){X}")
    print(f"{B}{'='*64}{X}\n")

    btc_rows = [r for r in dataset if r.get("btc_pct_move") is not None]
    n_btc = len(btc_rows)
    if n_btc:
        btc_up_up_won = sum(1 for r in btc_rows if r["btc_pct_move"] > 0 and r["up_won"])
        btc_up_total = sum(1 for r in btc_rows if r["btc_pct_move"] > 0)
        btc_dn_dn_won = sum(1 for r in btc_rows if r["btc_pct_move"] < 0 and not r["up_won"])
        btc_dn_total = sum(1 for r in btc_rows if r["btc_pct_move"] < 0)
        pct_dir_up = btc_up_up_won / btc_up_total * 100 if btc_up_total else 0
        pct_dir_dn = btc_dn_dn_won / btc_dn_total * 100 if btc_dn_total else 0
        print(f"  {B}Correlacion direccion BTC -> resultado mercado:{X}")
        print(f"    BTC up -> UP gano  :  {G}{pct_dir_up:.1f}%{X}  ({btc_up_up_won}/{btc_up_total})")
        print(f"    BTC dn -> DN gano  :  {G}{pct_dir_dn:.1f}%{X}  ({btc_dn_dn_won}/{btc_dn_total})")
        print()

    print(f"  {B}Calibracion BAIL_BTC_PCT (senal adelantada):{X}")
    thresholds = [0.20, 0.30, 0.35, 0.40, 0.50, 0.60, 0.75, 1.00]
    print(f"  {'Umbral':>8}  {'Triggered':>10}  {'Correct':>9}  {'False+':>7}  {'Precision':>10}")
    print(f"  {'-'*52}")
    best_bail_btc = None
    best_prec = 0.0
    for thr in thresholds:
        thr_rows = [r for r in btc_rows if r.get("btc_pct_high") is not None and r.get("btc_pct_low") is not None]
        triggered = [r for r in thr_rows if r["btc_pct_high"] >= thr or abs(r["btc_pct_low"] or 0) >= thr]
        if not triggered:
            continue
        correct = sum(
            1 for r in triggered
            if (r["btc_pct_high"] >= thr and r["up_won"])
            or (abs(r.get("btc_pct_low") or 0) >= thr and not r["up_won"])
        )
        false_pos = len(triggered) - correct
        precision = correct / len(triggered) * 100 if triggered else 0
        if len(triggered) >= 10 and precision > best_prec:
            best_prec = precision
            best_bail_btc = thr
        col = G if precision >= 70 else (Y if precision >= 55 else R)
        print(f"  {thr:>7.2f}%  {len(triggered):>10}  {correct:>9}  {false_pos:>7}  {col}{precision:>9.1f}%{X}")

    fill_proxy_pct = None
    fill_proxy_dec = None
    clob_rows = [r for r in dataset if _float(r.get("clob_ask_max_up")) is not None or _float(r.get("clob_ask_max_dn")) is not None]
    clob_rows = [r for r in clob_rows if _float(r.get("clob_ask_max_up")) or _float(r.get("clob_ask_max_dn"))]
    if clob_rows:
        # Fill proxy: % mercados donde ambos lados tuvieron ask >= 0.45 (orden a 0.45 podria haberse llenado en ambos)
        def _v(r: dict, k: str) -> float:
            x = r.get(k)
            return float(x) if x is not None and x != "" else 0.0
        both_touched_45 = sum(1 for r in clob_rows if _v(r, "clob_ask_max_up") >= 0.45 and _v(r, "clob_ask_max_dn") >= 0.45)
        fill_proxy_pct = both_touched_45 / len(clob_rows) * 100 if clob_rows else 0
        fill_proxy_dec = fill_proxy_pct / 100.0
        print(f"\n  {B}Fill rate (proxy desde CLOB):{X}")
        print(f"    Mercados con CLOB: {len(clob_rows)}  |  Ambos ask>=0.45: {both_touched_45}  ->  {fill_proxy_pct:.1f}%")
        print(f"    (Proxy = liquidez tocó 0.45 en ambos lados; fill real suele ser menor por latencia.)")
        print(f"\n  {B}Calibracion BAIL_PRICE (ask max del ganador):{X}")

        def _val(r: dict, key: str) -> float:
            v = r.get(key)
            return float(v) if v is not None and v != "" else 0.0

        for threshold in [0.62, 0.65, 0.68, 0.70, 0.72, 0.75, 0.80]:
            n_cross = sum(
                1 for r in clob_rows
                if (r["up_won"] and _val(r, "clob_ask_max_up") >= threshold)
                or (not r["up_won"] and _val(r, "clob_ask_max_dn") >= threshold)
            )
            fp = sum(
                1 for r in clob_rows
                if (r["up_won"] and _val(r, "clob_ask_max_up") >= threshold and _val(r, "clob_ask_max_dn") >= 0.45)
                or (not r["up_won"] and _val(r, "clob_ask_max_dn") >= threshold and _val(r, "clob_ask_max_up") >= 0.45)
            )
            coverage = n_cross / len(clob_rows) * 100 if clob_rows else 0
            fp_rate = fp / n_cross * 100 if n_cross else 0
            col = G if fp_rate < 10 else (Y if fp_rate < 20 else R)
            print(f"  bail={threshold:.2f}  cruzado={n_cross:>5} ({coverage:4.1f}%)  " f"false+ {col}{fp_rate:4.1f}%{X}")
    else:
        print(f"\n  {Y}Sin columnas CLOB (clob_ask_max_up/dn) - ejecuta sin --skip-clob para Fill proxy y BAIL_PRICE.{X}")
        print(f"  Fill real: mirar 'Fill real' en el session summary del bot (place_45_5m) o backtest_kelly.")

    print(f"\n  {B}Valores sugeridos para .env ({interval_tag}):{X}")
    env_key = "PLACE_45_BAIL_BTC_PCT" if interval_tag == "15m" else "PLACE_45_5M_BAIL_BTC_PCT"
    if best_bail_btc is not None:
        print(f"  {C}{env_key}={best_bail_btc}  # precision={best_prec:.1f}% en este dataset{X}")
    else:
        print(f"  {Y}No hay suficientes triggers para recomendar {env_key}{X}")
    print(f"  BAIL_PRICE=0.68 (5m) / 0.72 (15m) - revisa tabla false+ arriba si quieres afinar.")
    if clob_rows and fill_proxy_pct is not None:
        suggest = round(fill_proxy_dec, 2)
        conservative = round(min(0.99, fill_proxy_dec * 0.92), 2)
        if interval_tag == "5m":
            print(f"  {C}PLACE_45_5M_P_BOTH_FILL_MODEL={suggest}  # proxy dataset {fill_proxy_pct:.0f}%{X}")
            print(f"  {Y}  (conservador: PLACE_45_5M_P_BOTH_FILL_MODEL={conservative} si el fill real del bot sigue por debajo){X}")
        else:
            print(f"  {C}PLACE_45_P_BOTH_FILL_MODEL={suggest}  # proxy dataset {fill_proxy_pct:.0f}%{X}")
            print(f"  {Y}  (conservador: PLACE_45_P_BOTH_FILL_MODEL={conservative} si el fill real del bot sigue por debajo){X}")
    print()


def main():
    p = argparse.ArgumentParser(description="Analiza CSV de dataset 5m/15m (calibración BAIL_BTC_PCT, BAIL_PRICE)")
    p.add_argument("csv_path", help="Ruta al CSV (ej. data/dataset_5m_60d.csv)")
    p.add_argument("--interval", default=None, choices=["5m", "15m"], help="Inferido del nombre del archivo si no se indica")
    args = p.parse_args()
    path = Path(args.csv_path)
    if not path.exists():
        print(f"Error: no existe {path}", file=sys.stderr)
        sys.exit(1)
    tag = args.interval or ("5m" if "5m" in path.name else "15m")
    dataset = load_dataset(str(path))
    analyse(dataset, tag)


if __name__ == "__main__":
    main()
