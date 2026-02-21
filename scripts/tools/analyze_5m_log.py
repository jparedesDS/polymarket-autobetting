#!/usr/bin/env python3
"""
Resumen rápido de una sesión 5m a partir del log: último SESSION SUMMARY, fill real, ciclos, redeems.
No modifica nada; solo lee el log y muestra métricas.

Uso:
  python scripts/tools/analyze_5m_log.py
  python scripts/tools/analyze_5m_log.py logs/bot_5m_20260221.log
  python scripts/tools/analyze_5m_log.py --tail 500
"""
import re
import sys
from pathlib import Path

# Raíz del repo
_ROOT = Path(__file__).resolve().parent
while _ROOT.name != "scripts":
    _ROOT = _ROOT.parent
LOGS_DIR = _ROOT.parent / "logs"


def strip_ansi(s: str) -> str:
    return re.sub(r"\033\[[0-9;]*m", "", s)


def analyze(log_path: Path, tail_lines: int = 3000) -> dict:
    """Lee las últimas tail_lines del log y extrae el último SESSION SUMMARY + FILL_SUMMARY."""
    if not log_path.exists():
        return {"error": f"No existe: {log_path}"}

    with open(log_path, encoding="utf-8", errors="replace") as f:
        lines = f.readlines()

    if tail_lines > 0 and len(lines) > tail_lines:
        lines = lines[-tail_lines:]

    plain = [strip_ansi(l) for l in lines]
    out = {
        "file": str(log_path.name),
        "lines_read": len(lines),
        "ciclo_last": None,
        "orders_ok": None,
        "orders_err": None,
        "redemptions": None,
        "redeem_err": None,
        "ganancia_est": None,
        "entrados": None,
        "both": None,
        "one": None,
        "bail": None,
        "fill_real": None,
        "session_roi_pct": None,
    }

    re_ciclo = re.compile(r"#(\d+)\s+\[5m\]")
    re_ordenes = re.compile(r"[Oo]rdenes\s+.*?(\d+)\s+ok\s+(\d+)\s+err")
    re_redeems = re.compile(r"Redeems\s+.*?(\d+)\s+ok\s+(\d+)\s+err")
    re_ganancia = re.compile(r"Ganancia:\s+\+\$([\d.]+)")
    re_entrados = re.compile(r"Entrados:\s+(\d+)")
    re_ambos = re.compile(r"Ambos:\s+(\d+)")
    re_single = re.compile(r"Single:\s+(\d+)")
    re_bail = re.compile(r"Bail:\s+(\d+)")
    re_fill_real = re.compile(r"Fill real:\s+([\d.]+)%")
    re_fill_debug = re.compile(r"\[FILL_SUMMARY\] entered=(\d+)\s+both=(\d+)\s+one=(\d+)\s+bail=(\d+)\s+fill_real=([\d.]+)")
    re_session_roi = re.compile(r"Esta sesi[oó]n\s+.*?\(([+-]?[\d.]+)%\)")

    in_summary = False
    for line in plain:
        if "SESSION SUMMARY [5m]" in line:
            in_summary = True
            continue
        if in_summary:
            if (m := re_ciclo.search(line)):
                out["ciclo_last"] = int(m.group(1))
            if (m := re_ordenes.search(line)):
                out["orders_ok"] = int(m.group(1))
                out["orders_err"] = int(m.group(2))
            if (m := re_redeems.search(line)):
                out["redemptions"] = int(m.group(1))
                out["redeem_err"] = int(m.group(2))
            if (m := re_ganancia.search(line)):
                out["ganancia_est"] = float(m.group(1))
            if (m := re_entrados.search(line)):
                out["entrados"] = int(m.group(1))
            if (m := re_ambos.search(line)):
                out["both"] = int(m.group(1))
            if (m := re_single.search(line)):
                out["one"] = int(m.group(1))
            if (m := re_bail.search(line)):
                out["bail"] = int(m.group(1))
            if (m := re_fill_real.search(line)):
                out["fill_real"] = float(m.group(1))
            if (m := re_session_roi.search(line)):
                out["session_roi_pct"] = float(m.group(1))
            if "────" in line and out.get("ciclo_last") is not None:
                in_summary = False

    for line in plain[-500:]:
        if (m := re_fill_debug.search(line)):
            e, b, o, bail, fr = m.groups()
            out["entrados"] = int(e)
            out["both"] = int(b)
            out["one"] = int(o)
            out["bail"] = int(bail)
            out["fill_real"] = float(fr) * 100.0
            break

    return out


def main():
    import argparse
    p = argparse.ArgumentParser(description="Resumen de sesión 5m desde el log")
    p.add_argument("log", nargs="?", default=None, help="Ruta al log (default: último bot_5m_*.log en logs/)")
    p.add_argument("--tail", type=int, default=3000, help="Usar últimas N líneas (0 = todo)")
    args = p.parse_args()

    if args.log:
        log_path = Path(args.log)
        if not log_path.is_absolute():
            log_path = LOGS_DIR.parent / args.log
    else:
        logs = sorted(LOGS_DIR.glob("bot_5m_*.log"), key=lambda x: x.stat().st_mtime, reverse=True)
        if not logs:
            print("No se encontró ningún logs/bot_5m_*.log", file=sys.stderr)
            sys.exit(1)
        log_path = logs[0]

    r = analyze(log_path, tail_lines=args.tail)
    if r.get("error"):
        print(r["error"], file=sys.stderr)
        sys.exit(1)

    print(f"  Log: {r['file']}  (últimas {r['lines_read']} líneas)")
    print()
    if r.get("ciclo_last") is not None:
        print(f"  Ciclo último    : #{r['ciclo_last']}")
    if r.get("orders_ok") is not None:
        print(f"  Órdenes        : {r['orders_ok']} ok  {r['orders_err']} err")
    if r.get("redemptions") is not None:
        print(f"  Redeems        : {r['redemptions']} ok  {r['redeem_err']} err")
    if r.get("ganancia_est") is not None:
        print(f"  Ganancia est.   : +${r['ganancia_est']:.2f}")
    if r.get("session_roi_pct") is not None:
        print(f"  ROI sesión     : {r['session_roi_pct']:+.1f}%")
    if r.get("entrados") is not None and r.get("both") is not None:
        e, b = r["entrados"], r["both"]
        one = r.get("one") or 0
        bail = r.get("bail") or 0
        print(f"  Fill (entrados): {e}  both={b}  one={one}  bail={bail}")
    if r.get("fill_real") is not None:
        print(f"  Fill real      : {r['fill_real']:.1f}%")
    print()
    print("  TTLs/caché (place_45_5m): live_orders 3s, token_bal 6s, clob_bal 8s, market_info 20s.")
    print("  Afinado opcional: PLACE_45_5M_REDEEM_STATUS_POLL_INTERVAL=1 (más rápido al esperar redeem).")


if __name__ == "__main__":
    main()
