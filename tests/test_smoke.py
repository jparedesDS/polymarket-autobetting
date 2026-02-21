"""
Smoke tests post 500ms→0ms: fee_rate, caché, y estructura del bail.

Ejecutar desde la raíz del repo:
  python -m pytest tests/test_smoke.py -v
  python tests/test_smoke.py
"""
from __future__ import annotations

import sys
from pathlib import Path

# Raíz del proyecto
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_fee_rate_bps_returns_int():
    """get_fee_rate_bps devuelve int (>=0). Token inexistente → 0."""
    from src.bot.fee_rate import get_fee_rate_bps
    # Token que no existe en Polymarket → API 404 → 0
    fake_token = "0x0000000000000000000000000000000000000000"
    bps = get_fee_rate_bps(fake_token, client=None)
    assert isinstance(bps, int), "get_fee_rate_bps debe devolver int"
    assert bps >= 0, "get_fee_rate_bps debe ser >= 0"


def test_fee_rate_cache_hit():
    """Segunda llamada con el mismo token_id usa caché (mismo resultado, sin error)."""
    from src.bot.fee_rate import get_fee_rate_bps, _FEE_CACHE
    fake_token = "0x0000000000000000000000000000000000000001"
    # Limpiar caché para este token para tener un test determinista
    _FEE_CACHE.pop(fake_token, None)
    bps1 = get_fee_rate_bps(fake_token, client=None)
    bps2 = get_fee_rate_bps(fake_token, client=None)
    assert bps1 == bps2, "Caché: segunda llamada debe devolver el mismo valor"
    assert fake_token in _FEE_CACHE, "Caché debe contener el token tras la primera llamada"


def test_fee_rejection_hint():
    """get_fee_rejection_hint devuelve hint cuando el mensaje menciona fee."""
    from src.bot.fee_rate import get_fee_rejection_hint
    assert get_fee_rejection_hint("fee rate mismatch") is not None
    assert get_fee_rejection_hint("feeRateBps invalid") is not None
    assert get_fee_rejection_hint("something else") is None


def test_bail_path_uses_gather_and_ws_bid():
    """_do_bail ejecuta cancel y sell en paralelo (gather) y usa ws_bid para evitar REST."""
    script = ROOT / "scripts" / "place_45_5m.py"
    source = script.read_text(encoding="utf-8")
    # Buscar el cuerpo de _do_bail (def _do_bail ...)
    idx = source.find("async def _do_bail(")
    assert idx >= 0, "place_45_5m debe definir _do_bail"
    body = source[idx : idx + 1200]
    assert "gather" in body, "_do_bail debe usar asyncio.gather(cancel, sell)"
    assert "ws_bid" in body, "_do_bail debe pasar ws_bid a sell_at_bid"


def test_sell_at_bid_accepts_ws_bid():
    """sell_at_bid tiene parámetro ws_bid y rama que evita get_order_book."""
    script = ROOT / "scripts" / "place_45_5m.py"
    source = script.read_text(encoding="utf-8")
    idx = source.find("async def sell_at_bid(")
    assert idx >= 0, "place_45_5m debe definir sell_at_bid"
    body = source[idx : idx + 2200]
    assert "ws_bid" in body, "sell_at_bid debe tener y usar ws_bid"
    assert "get_order_book" in body, "sell_at_bid debe tener fallback REST (get_order_book)"


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
