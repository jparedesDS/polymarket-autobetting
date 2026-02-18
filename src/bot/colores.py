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
    _G = "\033[92m"
    _R = "\033[91m"
    _C = "\033[96m"
    _M = "\033[95m"
    _Y = "\033[93m"
    _B = "\033[94m"
    _X = "\033[0m"
except ImportError:
    _G = _R = _C = _M = _Y = _B = _X = ""


class Colores:
    """Acceso a códigos ANSI. Uso: C.G, C.R, C.X, etc."""
    G = _G   # Verde  - Compras
    R = _R   # Rojo   - Ventas
    C = _C   # Cyan   - Redeems
    M = _M   # Magenta - Alertas, precio recibido
    Y = _Y   # Amarillo - Saldo, destacado
    B = _B   # Azul   - Info general
    X = _X   # Reset


C = Colores()
