"""
Parsea el log de place_45_5m desde una hora dada y extrae fill real (Entrados, Ambos, Single, Bail).
Uso: python scripts/tools/parse_5m_log_fill.py [--since 16] [--log logs/bot_5m_YYYYMMDD.log]
"""
import re
import sys
import argparse
from datetime import datetime
from pathlib import Path

# Ra?z del repo (script en scripts/tools/)
_PROJECT_ROOT = Path(__file__).resolve().parent
while _PROJECT_ROOT.name != "scripts":
    _PROJECT_ROOT = _PROJECT_ROOT.parent
PROJECT_ROOT = _PROJECT_ROOT.parent

# Salida UTF-8 en Windows (evita UnicodeEncodeError con checkmarks)
if hasattr(sys.stdout, "buffer"):
    sys.stdout = __import__("io").TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")


def strip_ansi(s: str) -> str:
    return re.sub(r"\033\[[0-9;]*m", "", s)


def parse_log_since(log_path: Path, since_hour: int):
    """Lee el log y desde la primera l??nea con hora >= since_hour extrae los ??ltimos
    SESSION SUMMARY de cada sesi??n (entre dos 'Initializing SDK'), luego suma todo.
    """
    # [(\d+)] = optional line number in some grep outputs; we don't rely on it
    re_timestamp = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{1,2}):(\d{2}):(\d{2})")
    re_session_start = re.compile(r"Initializing SDK \(BTC 5m")
    re_summary_start = re.compile(r"SESSION SUMMARY \[5m\]")
    re_ordenes = re.compile(r"??rdenes\s+.*?(\d+)\s+ok\s+(\d+)\s+err")
    re_redeems = re.compile(r"Redeems\s+.*?(\d+)\s+ok\s+(\d+)\s+err")
    re_ganancia = re.compile(r"Ganancia:\s+\+\$([\d.]+)")
    re_entrados = re.compile(r"Entrados:\s+(\d+)")
    re_ambos = re.compile(r"Ambos:\s+(\d+)")
    re_single = re.compile(r"Single:\s+(\d+)")
    re_bail = re.compile(r"Bail:\s+(\d+)")

    sessions: list[dict] = []  # cada uno con last_summary {}
    current_session: dict | None = None
    in_block = False
    block: dict = {}

    with open(log_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            plain = strip_ansi(line)
            m_ts = re_timestamp.search(plain)
            hour = int(m_ts.group(2)) if m_ts else -1
            if m_ts and hour < since_hour:
                continue  # skip before since_hour

            if re_session_start.search(plain):
                if current_session is not None and block:
                    current_session["last_summary"] = block.copy()
                current_session = {"start": plain[:50] if m_ts else "", "last_summary": {}}
                sessions.append(current_session)
                block = {}
                in_block = False
                continue

            if re_summary_start.search(plain) and current_session is not None:
                if block:
                    current_session["last_summary"] = block.copy()
                block = {}
                in_block = True
                continue

            if not in_block or current_session is None:
                continue

            if (mo := re_ordenes.search(plain)):
                block["orders_ok"] = int(mo.group(1))
                block["orders_err"] = int(mo.group(2))
            if (mo := re_redeems.search(plain)):
                block["redemptions"] = int(mo.group(1))
                block["redeem_err"] = int(mo.group(2))
            if (mo := re_ganancia.search(plain)):
                block["gain"] = float(mo.group(1))
            if (mo := re_entrados.search(plain)):
                block["markets_entered"] = int(mo.group(1))
            if (mo := re_ambos.search(plain)):
                block["pairs_both"] = int(mo.group(1))
            if (mo := re_single.search(plain)):
                block["pairs_one"] = int(mo.group(1))
            if (mo := re_bail.search(plain)):
                block["bails"] = int(mo.group(1))

        if current_session is not None and block:
            current_session["last_summary"] = block.copy()

    return sessions


def main():
    ap = argparse.ArgumentParser(description="Parse 5m bot log for fill stats since hour")
    ap.add_argument("--log", type=Path, default=None, help="Log file path")
    ap.add_argument("--since", type=int, default=16, help="Consider lines from this hour (0-23)")
    args = ap.parse_args()

    if args.log is None:
        today = datetime.now().strftime("%Y%m%d")
        args.log = Path(PROJECT_ROOT) / "logs" / f"bot_5m_{today}.log"
    if not args.log.exists():
        print(f"Log no encontrado: {args.log}")
        return 1

    sessions = parse_log_since(args.log, args.since)
    if not sessions:
        print(f"Ninguna sesi??n encontrada desde las {args.since}:00 en {args.log}")
        return 0

    # Sumar ??ltimos summary de cada sesi??n (cada sesi??n aporta su acumulado; al reiniciar se resetea)
    total = {
        "orders_ok": 0, "orders_err": 0, "redemptions": 0, "redeem_err": 0,
        "markets_entered": 0, "pairs_both": 0, "pairs_one": 0, "bails": 0,
        "gain": 0.0,
    }
    for s in sessions:
        ls = s.get("last_summary") or {}
        for k in total:
            if k in ls:
                total[k] += ls[k] if k != "gain" else float(ls[k])

    n_resolved = total["pairs_both"] + total["pairs_one"] + total["bails"]
    p_fill_real = (total["pairs_both"] / n_resolved) if n_resolved > 0 else None

    print(f"\n--- Log: {args.log.name} (desde las {args.since}:00) ---")
    print(f"Sesiones consideradas: {len(sessions)}")
    print()
    print("  Actividad (suma ??ltimos summary por sesi??n):")
    print(f"    ??rdenes colocadas: {total['orders_ok']}  fallos: {total['orders_err']}")
    print(f"    Redeems ok: {total['redemptions']}  err: {total['redeem_err']}  Ganancia: +${total['gain']:.2f}")
    print(f"    Mercados entrados: {total['markets_entered']}")
    print(f"    Ambos (par completo): {total['pairs_both']}  Single: {total['pairs_one']}  Bail: {total['bails']}")
    if n_resolved > 0:
        print(f"    Fill real (ambos / resueltos): {total['pairs_both']}/{n_resolved} = {p_fill_real:.1%}")
    else:
        print("    Fill real: ??? (sin mercados resueltos a??n)")
    print()

    if p_fill_real is not None:
        print("  Recalibraci??n sugerida:")
        print(f"    PLACE_45_5M_P_BOTH_FILL_MODEL={p_fill_real:.2f}  (o --fill-both {p_fill_real:.2f} en backtest)")
        print("    Para ver E[ROI] con este fill:")
        print(f"      python scripts/tools/backtest_kelly.py --interval 5m --fill-both {p_fill_real:.2f} --bail-price 0.68 --days 7 --sims 5000")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
