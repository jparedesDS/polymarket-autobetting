"""Feed de precio BTC/USD en tiempo real usando el RTDS de Polymarket.

Endpoint: wss://ws-live-data.polymarket.com
Canales:
  - crypto_prices           → Binance BTCUSDT (spot, tick a tick)
  - crypto_prices_chainlink → Chainlink BTC/USD (el oráculo que usa Polymarket
                               para resolver los mercados 15m y 5m)

Por qué esto importa:
  El bail-out de place_45 se dispara cuando el ask del token UP supera un
  umbral (e.g. 0.72). El libro CLOB de Polymarket tarda segundos/decenas de
  segundos en reflejar movimientos bruscos de BTC. Con este feed tenemos el
  precio real de BTC antes que el libro de órdenes lo reprecie, lo que
  permite disparar el bail-out con mayor anticipación.

Uso típico:
    feed = WSBtcPriceFeed()
    await feed.start()
    ...
    price = feed.get_price()          # último precio Binance
    cl_price = feed.get_chainlink()   # último precio Chainlink
    pct = feed.pct_move(base_price)   # % de cambio desde base_price

Nota sobre Chainlink: Polymarket ofrece una API key patrocinada para mercados
crypto 15m (ver https://pm-ds-request.streams.chain.link/). Sin key, el canal
chainlink puede no emitir datos → el feed cae back a Binance.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from typing import Any, Optional

logger = logging.getLogger(__name__)

RTDS_URL = "wss://ws-live-data.polymarket.com"
PING_INTERVAL_S = 5.0   # RTDS requiere PING cada 5s (distinto del CLOB)
MAX_BACKOFF_S = 30.0

# Símbolo Binance (minúsculas)
BINANCE_SYMBOL = "btcusdt"
# Símbolo Chainlink
CHAINLINK_SYMBOL = "btc/usd"


class WSBtcPriceFeed:
    """Feed de precio BTC/USD en tiempo real vía RTDS de Polymarket.

    Mantiene dos precios:
      _binance_price   : actualizado tick a tick desde Binance (~1-2 s lag)
      _chainlink_price : actualizado desde Chainlink (~1-5 s lag, oráculo real)
      _binance_ts      : timestamp de la última actualización Binance
      _chainlink_ts    : timestamp de la última actualización Chainlink
    """

    def __init__(self, url: str = RTDS_URL) -> None:
        self._url = url
        self._binance_price: Optional[float] = None
        self._chainlink_price: Optional[float] = None
        self._binance_ts: float = 0.0
        self._chainlink_ts: float = 0.0
        self._ws: Any = None
        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self._connected = asyncio.Event()
        self._backoff_s = 1.0
        self._last_rtds_log_ts: dict[str, float] = {}  # throttle DEBUG a cada 30s por fuente
        self._rtds_log_interval_s = 30.0
        # Historial (ts, price) Binance para filtro de volatilidad (últimos ~2 min)
        self._binance_history: deque[tuple[float, float]] = deque(maxlen=2000)
        self._history_max_age_s = 130.0

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------

    @property
    def is_connected(self) -> bool:
        return self._connected.is_set()

    def get_price(self, max_age_s: float = 10.0) -> Optional[float]:
        """Precio Binance más reciente. None si más antiguo que max_age_s."""
        if self._binance_price is None:
            return None
        if time.time() - self._binance_ts > max_age_s:
            return None
        return self._binance_price

    def get_chainlink(self, max_age_s: float = 15.0) -> Optional[float]:
        """Precio Chainlink más reciente. None si más antiguo que max_age_s."""
        if self._chainlink_price is None:
            return None
        if time.time() - self._chainlink_ts > max_age_s:
            return None
        return self._chainlink_price

    def best_price(self) -> Optional[float]:
        """Devuelve Chainlink si disponible, si no Binance."""
        cl = self.get_chainlink()
        if cl is not None:
            return cl
        return self.get_price()

    def pct_move(self, base_price: float, max_age_s: float = 10.0) -> Optional[float]:
        """Retorna el % de cambio del precio actual respecto a base_price.

        Positivo = BTC subió (beneficia a UP, perjudica a DN).
        Negativo = BTC bajó (beneficia a DN, perjudica a UP).
        None si no hay precio fresco disponible.
        """
        current = self.best_price() or self.get_price(max_age_s)
        if current is None or base_price <= 0:
            return None
        return (current - base_price) / base_price * 100.0

    def is_btc_up(self, base_price: float, threshold_pct: float = 0.0) -> Optional[bool]:
        """True si BTC está > base_price + threshold_pct%."""
        pct = self.pct_move(base_price)
        if pct is None:
            return None
        return pct > threshold_pct

    def pct_move_over_last_seconds(self, seconds: float = 120.0, min_history_s: float = 45.0) -> Optional[float]:
        """% de cambio del precio BTC (Binance) en los últimos `seconds` segundos.

        Requiere al menos `min_history_s` de historial; si no hay datos, retorna None (no filtrar).
        Útil para filtro de volatilidad: no entrar si |movimiento| > umbral.
        """
        now = time.time()
        current = self._binance_price
        if current is None or current <= 0:
            return None
        # Mantener solo puntos dentro de la ventana solicitada
        while self._binance_history and self._binance_history[0][0] < now - seconds:
            self._binance_history.popleft()
        if not self._binance_history:
            return None
        oldest_ts, oldest_price = self._binance_history[0]
        if oldest_ts > now - min_history_s:
            return None
        if oldest_price is None or oldest_price <= 0:
            return None
        return (current - oldest_price) / oldest_price * 100.0

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Inicia el feed en background. Espera conexión hasta 8s."""
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        try:
            await asyncio.wait_for(self._connected.wait(), timeout=8.0)
        except asyncio.TimeoutError:
            logger.warning("RTDS BTC feed no conectó en 8s — reintentará en background")

    async def close(self) -> None:
        self._stop_event.set()
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._connected.clear()
        self._ws = None

    # ------------------------------------------------------------------
    # Loop interno
    # ------------------------------------------------------------------

    async def _run_loop(self) -> None:
        try:
            import websockets
        except ImportError:
            logger.error("websockets no instalado — RTDS BTC feed desactivado")
            return

        while not self._stop_event.is_set():
            try:
                async with websockets.connect(
                    self._url,
                    ping_interval=PING_INTERVAL_S,
                    ping_timeout=PING_INTERVAL_S,
                    close_timeout=5.0,
                    max_size=2**18,
                ) as ws:
                    self._ws = ws
                    self._connected.set()
                    self._backoff_s = 1.0
                    logger.info("RTDS BTC feed conectado a %s", self._url)

                    await self._subscribe(ws)

                    async for raw in ws:
                        if self._stop_event.is_set():
                            break
                        try:
                            msg = json.loads(raw) if isinstance(raw, str) else json.loads(raw.decode())
                            self._handle_message(msg)
                        except json.JSONDecodeError:
                            pass
                        except Exception as e:
                            logger.warning("RTDS message error: %s", e)

            except asyncio.CancelledError:
                break
            except Exception as e:
                self._connected.clear()
                self._ws = None
                if self._stop_event.is_set():
                    break
                logger.warning(
                    "RTDS BTC feed desconectado: %s — reconectando en %.1fs",
                    e, self._backoff_s,
                )
                await asyncio.sleep(self._backoff_s)
                self._backoff_s = min(self._backoff_s * 2, MAX_BACKOFF_S)

        self._connected.clear()
        self._ws = None

    async def _subscribe(self, ws: Any) -> None:
        """Suscribirse a crypto_prices (Binance) y crypto_prices_chainlink."""
        subscriptions = [
            {
                "topic": "crypto_prices",
                "type": "update",
                "filters": BINANCE_SYMBOL,
            },
            {
                "topic": "crypto_prices_chainlink",
                "type": "*",
                "filters": json.dumps({"symbol": CHAINLINK_SYMBOL}),
            },
        ]
        msg = {"action": "subscribe", "subscriptions": subscriptions}
        try:
            await ws.send(json.dumps(msg))
            logger.info("RTDS suscrito a %s (Binance) y %s (Chainlink)", BINANCE_SYMBOL, CHAINLINK_SYMBOL)
        except Exception as e:
            logger.warning("RTDS subscribe failed: %s", e)

    def _handle_message(self, msg: Any) -> None:
        if not isinstance(msg, dict):
            return
        topic = msg.get("topic", "")
        payload = msg.get("payload", {})
        if not isinstance(payload, dict):
            return

        value_raw = payload.get("value")
        if value_raw is None:
            return
        try:
            value = float(value_raw)
        except (TypeError, ValueError):
            return

        now = time.time()
        if topic == "crypto_prices":
            symbol = payload.get("symbol", "")
            if symbol == BINANCE_SYMBOL:
                self._binance_price = value
                self._binance_ts = now
                # Historial para pct_move_over_last_seconds (filtro volatilidad 5m)
                while self._binance_history and self._binance_history[0][0] < now - self._history_max_age_s:
                    self._binance_history.popleft()
                self._binance_history.append((now, value))
                if now - self._last_rtds_log_ts.get("binance", 0) >= self._rtds_log_interval_s:
                    self._last_rtds_log_ts["binance"] = now
                    logger.debug("RTDS Binance BTC=%.2f", value)

        elif topic == "crypto_prices_chainlink":
            symbol = payload.get("symbol", "")
            if symbol == CHAINLINK_SYMBOL:
                self._chainlink_price = value
                self._chainlink_ts = now
                if now - self._last_rtds_log_ts.get("chainlink", 0) >= self._rtds_log_interval_s:
                    self._last_rtds_log_ts["chainlink"] = now
                    logger.debug("RTDS Chainlink BTC=%.2f", value)
