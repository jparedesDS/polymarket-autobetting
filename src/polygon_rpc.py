"""
Polygon RPC: primer URL que responda (POLYGON_RPC en .env) y fallbacks si falla.
Una vez elegido un RPC válido se cachea por proceso; no relentiza cuando el primero va bien.
"""

import logging
import os

log = logging.getLogger(__name__)

# Primario: env. Fallbacks si el primero falla (públicos, sin API key).
_DEFAULT_RPC = "https://polygon.drpc.org"
_FALLBACK_RPCS = [
    "https://polygon.publicnode.com",
    "https://polygon-mainnet.gateway.tatum.io",
    "https://polygon-public.nodies.app",
    "https://1rpc.io/matic",
    "https://polygon.api.onfinality.io/public",
    "https://137.rpc.thirdweb.com",
]

_cached_rpc_url: str | None = None


def _rpc_urls() -> list[str]:
    primary = (os.getenv("POLYGON_RPC", "") or "").strip() or _DEFAULT_RPC
    urls = [primary]
    for u in _FALLBACK_RPCS:
        if u != primary and u not in urls:
            urls.append(u)
    return urls


def get_polygon_w3(timeout: int = 12):
    """
    Devuelve una instancia Web3 conectada a Polygon.
    Prueba POLYGON_RPC (o default) y, si falla, los fallbacks en orden.
    Cachea el primer RPC que responda para este proceso.
    """
    global _cached_rpc_url
    from web3 import Web3

    if _cached_rpc_url is not None:
        return Web3(
            Web3.HTTPProvider(_cached_rpc_url, request_kwargs={"timeout": timeout})
        )

    urls = _rpc_urls()
    last_err = None
    for url in urls:
        try:
            w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": timeout}))
            _ = w3.eth.block_number
            _cached_rpc_url = url
            if url != urls[0]:
                log.info("Polygon RPC: usando fallback %s", url[:50] + "…")
            return w3
        except Exception as e:
            last_err = e
            log.debug("Polygon RPC falló %s: %s", url[:40], e)
            continue

    raise RuntimeError(
        f"No se pudo conectar a ningún Polygon RPC (probados {len(urls)}). Último error: {last_err}"
    )
