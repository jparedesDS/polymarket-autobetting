#!/usr/bin/env python3
"""Recorta un archivo de log dejando solo las últimas N bytes (evita archivos de 70+ MB que ralentizan lectura).

Uso:
  python scripts/tools/trim_log_tail.py logs/bot_5m_20260222_2.log
  python scripts/tools/trim_log_tail.py logs/bot_5m_20260222_2.log 5242880   # últimos 5 MB
"""
import sys
from pathlib import Path

DEFAULT_TAIL_BYTES = 2 * 1024 * 1024  # 2 MB


def main():
    if len(sys.argv) < 2:
        print(__doc__.strip(), file=sys.stderr)
        sys.exit(1)
    path = Path(sys.argv[1])
    tail_bytes = int(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_TAIL_BYTES
    if not path.exists():
        print(f"No existe: {path}", file=sys.stderr)
        sys.exit(1)
    size = path.stat().st_size
    if size <= tail_bytes:
        print(f"El archivo ya tiene {size} bytes (<= {tail_bytes}). No se recorta.")
        return
    try:
        with open(path, "rb") as f:
            f.seek(max(0, size - tail_bytes))
            tail = f.read()
    except OSError as e:
        print(f"Error leyendo {path}: {e}", file=sys.stderr)
        sys.exit(1)
    new_path = path.with_suffix(path.suffix + ".new")
    try:
        with open(new_path, "wb") as f:
            f.write(tail)
    except OSError as e:
        print(f"Error escribiendo {new_path}: {e}", file=sys.stderr)
        sys.exit(1)
    backup = path.with_suffix(path.suffix + ".bak")
    try:
        path.replace(backup)
        new_path.replace(path)
    except OSError as e:
        print(f"Error al reemplazar (¿archivo en uso?): {e}", file=sys.stderr)
        try:
            new_path.unlink(missing_ok=True)
        except OSError:
            pass
        sys.exit(1)
    print(f"Recortado: {size} -> {len(tail)} bytes. Respaldo en {backup.name}")


if __name__ == "__main__":
    main()
