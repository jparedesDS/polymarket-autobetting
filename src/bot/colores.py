"""
Paleta de colores para salida en consola.

Reglas:
- Verde (G): Compras
- Rojo (R): Ventas
- Cyan (C): Redeems
- Magenta (M): Alertas, precio recibido en ventas
- Amarillo (Y): Saldo USDC, info destacada
- Azul (B): Info general, mercados
- X: Reset
"""

try:
    import colorama
    colorama.init()
    _X = "\033[0m"
    _B = "\033[1;34m"   # Blue - general
    _G = "\033[1;32m"  # Green - buys
    _R = "\033[1;31m"  # Red - sells
    _Y = "\033[1;33m"  # Yellow - balance, highlights
    _C = "\033[1;36m"  # Cyan - redeems
    _M = "\033[1;35m"  # Magenta - alerts
    _COMPRA = _G
    _VENTA = "\033[1;33m"   # Yellow - sell placed
    _REDEEM = _C
except ImportError:
    _X = _B = _G = _R = _Y = _C = _M = _COMPRA = _VENTA = _REDEEM = ""


class Colores:
    """Console colors: B=blue, G=green, R=red, Y=yellow, C=cyan, M=magenta; COMPRA/VENTA/REDEEM for real actions."""
    X = _X
    B, G, R, Y, C, M = _B, _G, _R, _Y, _C, _M
    COMPRA = _COMPRA
    VENTA = _VENTA
    REDEEM = _REDEEM


C = Colores()
