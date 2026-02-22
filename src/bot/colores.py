"""
Paleta de colores para salida en consola.
Dracula Theme: https://www.color-hex.com/color-palette/93326
- #9580ff purple, #8aff80 green, #ff80bf pink, #ffff80 yellow, #ff9580 orange
"""

try:
    import colorama
    colorama.init()
    _X = "\033[0m"
    # ANSI 24-bit (True Color) — Dracula palette
    _B = "\033[38;2;149;128;255m"   # #9580ff — info general, mercados
    _G = "\033[38;2;138;255;128m"   # #8aff80 — compras
    _R = "\033[38;2;255;149;128m"  # #ff9580 — ventas
    _Y = "\033[38;2;255;255;128m"  # #ffff80 — saldo, destacado
    _C = "\033[38;2;255;128;191m"  # #ff80bf — redeems
    _M = "\033[38;2;255;128;191m"  # #ff80bf — alertas
    _COMPRA = _G
    _VENTA = _R   # orange — sell placed
    _REDEEM = _C
except ImportError:
    _X = _B = _G = _R = _Y = _C = _M = _COMPRA = _VENTA = _REDEEM = ""


class Colores:
    """Consola: paleta Dracula. B=purple, G=green, R=orange, Y=yellow, C/M=pink; COMPRA/VENTA/REDEEM."""
    X = _X
    B, G, R, Y, C, M = _B, _G, _R, _Y, _C, _M
    COMPRA = _COMPRA
    VENTA = _VENTA
    REDEEM = _REDEEM


C = Colores()
