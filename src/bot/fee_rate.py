"""Fee rate for Polymarket CLOB (fee-enabled crypto markets).

Desde ene/feb 2026 los mercados 5m/15m crypto tienen taker fee dinámico.
La CLOB exige incluir feeRateBps en la firma de la orden; si no coincide,
rechaza la orden. No hardcodear: consultar antes de cada orden.

API: GET https://clob.polymarket.com/fee-rate?token_id={token_id}
Respuesta: {"base_fee": 30} (basis points). 404 = mercado sin fee → 0.
"""

from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)

FEE_RATE_URL = "https://clob.polymarket.com/fee-rate"
FEE_RATE_TIMEOUT_S = 3.0
FEE_RATE_MAX_RETRIES = 2  # 3 intentos en total (1 + 2 retries)
# Cache por token_id: (bps, timestamp). TTL corto para no pasarnos si Polymarket cambia el rate.
_FEE_CACHE: dict[str, tuple[int, float]] = {}
_FEE_CACHE_TTL_S = 120.0


def get_fee_rate_bps(token_id: str, client: object | None = None) -> int:
    """Obtiene la fee rate en basis points para un token_id.

    Usa caché con TTL (2 min) para no repetir GET en la misma ventana.
    Si se pasa client (ClobClient) y tiene método get_fee_rate, lo usa.
    Si no, hace GET al endpoint público. En 404 o error devuelve 0.
    """
    now = time.monotonic()
    if token_id in _FEE_CACHE:
        bps, cached_at = _FEE_CACHE[token_id]
        if now - cached_at < _FEE_CACHE_TTL_S:
            return bps
        del _FEE_CACHE[token_id]

    if client is not None:
        try:
            if callable(getattr(client, "get_fee_rate", None)):
                out = client.get_fee_rate(token_id)
                if isinstance(out, dict) and "base_fee" in out:
                    bps = int(out["base_fee"])
                    _FEE_CACHE[token_id] = (bps, now)
                    if bps > 0:
                        logger.debug("fee_rate_bps=%d for token %s... (client)", bps, token_id[:20])
                    return bps
                if isinstance(out, (int, float)):
                    bps = int(out)
                    _FEE_CACHE[token_id] = (bps, now)
                    if bps > 0:
                        logger.debug("fee_rate_bps=%d for token %s... (client)", bps, token_id[:20])
                    return bps
        except Exception as e:
            logger.debug("get_fee_rate from client failed for %s: %s", token_id[:16], e)

    import httpx
    last_err: Exception | None = None
    for attempt in range(FEE_RATE_MAX_RETRIES + 1):
        try:
            with httpx.Client(timeout=FEE_RATE_TIMEOUT_S) as http:
                r = http.get(FEE_RATE_URL, params={"token_id": token_id})
                if r.status_code == 404:
                    _FEE_CACHE[token_id] = (0, now)
                    return 0
                r.raise_for_status()
                data = r.json()
                bps = int(data.get("base_fee", 0))
                _FEE_CACHE[token_id] = (bps, now)
                if bps > 0:
                    logger.debug("fee_rate_bps=%d for token %s...", bps, token_id[:20])
                return bps
        except (httpx.TimeoutException, httpx.ConnectError, httpx.HTTPStatusError) as e:
            last_err = e
            retryable = isinstance(e, (httpx.TimeoutException, httpx.ConnectError)) or (
                getattr(e, "response", None) is not None and getattr(e.response, "status_code", 0) >= 500
            )
            if attempt < FEE_RATE_MAX_RETRIES and retryable:
                logger.debug("fee-rate attempt %d failed for %s: %s — retrying", attempt + 1, token_id[:16], e)
                time.sleep(0.3 * (attempt + 1))
                continue
            break
        except Exception as e:
            last_err = e
            break
    logger.debug("fee-rate API request failed for %s: %s", token_id[:16], last_err)
    return 0


def get_fee_rejection_hint(err_msg: str) -> str | None:
    """Si el mensaje de error sugiere rechazo por fee/feeRateBps, devuelve un hint para el log."""
    if not err_msg:
        return None
    low = err_msg.lower()
    if any(k in low for k in ("fee", "feerate", "fee_rate", "basis point", "bps", "rate bps")):
        return (
            "Posible rechazo por fee: consultar GET /fee-rate?token_id=... "
            "o esperar a que expire la caché (2 min) si Polymarket cambió el rate."
        )
    return None
