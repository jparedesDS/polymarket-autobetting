"""
Formato de cantidades en USD para consola y Telegram.
Solo visualización; no modifica lógica ni sincronización.
"""


def format_usd(value: float, decimals: int = 2, signed: bool = False) -> str:
    """
    Formatea un valor como dólares: "$92.25" o "$1,234.56".
    signed=True: "+$2.50" / "-$1.00".
    """
    if value is None or (isinstance(value, float) and (value != value)):  # NaN
        return "—"
    try:
        x = float(value)
    except (TypeError, ValueError):
        return "—"
    if signed:
        s = "+" if x >= 0 else ""
        return f"{s}${x:,.{decimals}f}"
    return f"${x:,.{decimals}f}"


def format_usd_width(value: float, width: int = 12, decimals: int = 2) -> str:
    """
    Formatea USD y rellena por la izquierda hasta `width` para alinear columnas.
    Útil en Telegram/consola para que cantidades queden alineadas.
    """
    s = format_usd(value, decimals=decimals)
    return s.rjust(width)
