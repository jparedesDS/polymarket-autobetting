"""WebSocket order book feed for real-time price updates.

Connects to Polymarket's CLOB WebSocket endpoint for live order book data.
Falls back gracefully — the REST get_order_book() path remains available.

Canales usados:
  - book            : snapshot completo al suscribirse y tras cada trade
  - price_change    : delta incremental de niveles
  - best_bid_ask    : push directo del mejor bid/ask (custom_feature_enabled)
  - market_resolved : evento cuando el mercado cierra (custom_feature_enabled)
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
# Polymarket docs: Market channel — send PING every 10s; server responds PONG.
PING_INTERVAL_S = 10.0
# Si no llegan updates para un token en este tiempo, el libro se considera
# stale y get_book devuelve None. best_bid_ask mantiene _best_ask separado
# sin expirar, así check_bail_out nunca pierde el precio.
IDLE_TIMEOUT_S = 15.0
MAX_BACKOFF_S = 15.0
# Máximo tiempo (segundos) que se confía en _best_bid/_best_ask sin actualización
# WS. Pasado este tiempo, get_best_bid/ask devuelve None para forzar REST fallback.
# 0 = nunca expira. 300s = 5 min (cubre duración completa de un mercado 5m).
BEST_PRICE_MAX_AGE_S = 300.0
# Si un token suscrito lleva más de este tiempo sin updates, re-enviar subscribe
# para refrescar el snapshot del servidor.
STALE_RESUBSCRIBE_INTERVAL_S = 180.0


class WSBookFeed:
    """WebSocket-based order book feed with automatic reconnection.

    Novedades frente a la versión anterior:
    - custom_feature_enabled=True → recibe best_bid_ask y market_resolved
    - _best_ask/_best_bid: caché directa del push best_bid_ask (sin expirar)
    - on_market_resolved: callback(condition_id, winning_asset_id) para redeem inmediato
    """

    def __init__(self, url: str = WS_URL) -> None:
        self._url = url
        self._token_ids: list[str] = []
        self._books: Dict[str, Dict[str, List[Dict[str, str]]]] = {}
        self._last_update_ts: Dict[str, float] = {}
        # Caché directa de best_bid_ask; _best_ts guarda cuándo se recibió el último push
        self._best_ask: Dict[str, float] = {}
        self._best_bid: Dict[str, float] = {}
        self._best_ts: Dict[str, float] = {}  # timestamp del último push por token
        # Callback opcional: se llama cuando llega market_resolved
        self.on_market_resolved: Optional[Callable[[str, str], None]] = None
        self._ws: Any = None
        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self._connected = asyncio.Event()
        self._backoff_s = 1.0
        # Throttle DEBUG por token para no inflar logs (book/best_bid_ask cada ~15s por token)
        self._last_debug_ts: Dict[str, float] = {}
        self._debug_log_interval_s = 15.0

    @property
    def is_connected(self) -> bool:
        return self._connected.is_set()

    def get_book(self, token_id: str) -> Optional[Dict]:
        """Get cached order book for a token. Returns None if no data."""
        book = self._books.get(token_id)
        if not book:
            return None
        last_ts = self._last_update_ts.get(token_id, 0)
        if time.time() - last_ts > IDLE_TIMEOUT_S:
            logger.debug("WS book stale for %s (%.0fs old)", token_id[:12], time.time() - last_ts)
            return None
        return book

    def _best_cache_valid(self, token_id: str) -> bool:
        """True si el último push de best_bid_ask está dentro de BEST_PRICE_MAX_AGE_S."""
        if BEST_PRICE_MAX_AGE_S <= 0:
            return True
        ts = self._best_ts.get(token_id, 0)
        age = time.time() - ts
        if age > BEST_PRICE_MAX_AGE_S:
            logger.debug("best_bid_ask stale for %s (%.0fs > %.0fs)", token_id[:12], age, BEST_PRICE_MAX_AGE_S)
            return False
        return True

    def get_best_bid(self, token_id: str) -> Optional[float]:
        """Best bid: primero usa caché directa de best_bid_ask (si no está stale), luego el libro."""
        cached = self._best_bid.get(token_id)
        if cached is not None and self._best_cache_valid(token_id):
            return cached
        book = self.get_book(token_id)
        if not book or not book.get("bids"):
            return None
        try:
            return max(float(b["price"]) for b in book["bids"])
        except (KeyError, ValueError):
            return None

    def get_best_ask(self, token_id: str) -> Optional[float]:
        """Best ask: primero usa caché directa de best_bid_ask (si no está stale), luego el libro.

        La caché directa es clave para check_bail_out: si el libro CLOB queda
        stale (IDLE_TIMEOUT_S) pero llegó un best_bid_ask push reciente,
        el precio sigue disponible y el bail no se pierde.
        """
        cached = self._best_ask.get(token_id)
        if cached is not None and self._best_cache_valid(token_id):
            return cached
        book = self.get_book(token_id)
        if not book or not book.get("asks"):
            return None
        try:
            return min(float(a["price"]) for a in book["asks"])
        except (KeyError, ValueError):
            return None

    def cleanup_tokens(self, active_token_ids: list[str]) -> None:
        """Elimina de los cachés internos los tokens que ya no se monitorean.

        Previene memory leaks en sesiones largas con muchos mercados distintos.
        Llamar periódicamente con la lista de tokens activos.
        """
        active = set(active_token_ids)
        for store in (self._books, self._last_update_ts, self._best_ask, self._best_bid, self._best_ts):
            stale = [k for k in list(store.keys()) if k not in active]
            for k in stale:
                store.pop(k, None)
        # Limpiar throttle de DEBUG (keys: "book_<token_id>", "bba_<token_id>")
        for key in list(self._last_debug_ts.keys()):
            tid = key[5:] if key.startswith("book_") else (key[4:] if key.startswith("bba_") else None)
            if tid is not None and tid not in active:
                self._last_debug_ts.pop(key, None)
        # Mantener _token_ids en sync (solo activos)
        self._token_ids = [t for t in self._token_ids if t in active]

    async def start(self, token_ids: list[str]) -> None:
        """Start the WS feed for the given token IDs."""
        self._token_ids = list(token_ids)
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())
        try:
            await asyncio.wait_for(self._connected.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            logger.warning("WS feed did not connect within 5s — will retry in background")

    async def subscribe(self, token_ids: list[str]) -> None:
        """Subscribe to additional token IDs on existing connection."""
        new_ids = [t for t in token_ids if t not in self._token_ids]
        if not new_ids:
            return
        self._token_ids.extend(new_ids)
        if self._ws is not None:
            await self._send_subscribe(new_ids)

    async def close(self) -> None:
        """Stop the WS feed."""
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

    async def _resubscribe_stale_tokens(self) -> None:
        """Re-envía suscripción para tokens con datos stale (sin updates recientes).

        Esto fuerza al servidor a re-enviar el snapshot del libro, renovando
        los precios best_bid_ask para los mercados activos.
        """
        if self._ws is None or not self._token_ids:
            return
        now = time.time()
        stale = [
            t for t in self._token_ids
            if now - self._last_update_ts.get(t, 0) > STALE_RESUBSCRIBE_INTERVAL_S
        ]
        if stale:
            logger.debug("WS re-subscribing %d stale token(s)", len(stale))
            await self._send_subscribe(stale)

    async def _run_loop(self) -> None:
        """Main loop: connect, subscribe, listen, reconnect on failure."""
        try:
            import websockets
        except ImportError:
            logger.error("websockets package not installed — WS feed disabled")
            return

        while not self._stop_event.is_set():
            try:
                async with websockets.connect(
                    self._url,
                    ping_interval=PING_INTERVAL_S,
                    ping_timeout=PING_INTERVAL_S,
                    close_timeout=5.0,
                    max_size=2**20,
                ) as ws:
                    self._ws = ws
                    self._connected.set()
                    self._backoff_s = 1.0
                    logger.info("WS book feed connected to %s", self._url)

                    if self._token_ids:
                        await self._send_subscribe(self._token_ids)

                    _last_resubscribe_check = time.time()
                    async for raw in ws:
                        if self._stop_event.is_set():
                            break
                        try:
                            msg = json.loads(raw) if isinstance(raw, str) else json.loads(raw.decode())
                            self._handle_message(msg)
                        except json.JSONDecodeError:
                            logger.debug("WS non-JSON message: %s", raw[:100] if raw else "")
                        except Exception as e:
                            logger.warning("WS message handling error: %s", e)

                        # Periódicamente re-suscribir tokens stale para refrescar snapshots
                        _now = time.time()
                        if _now - _last_resubscribe_check >= STALE_RESUBSCRIBE_INTERVAL_S:
                            _last_resubscribe_check = _now
                            asyncio.create_task(self._resubscribe_stale_tokens())

            except asyncio.CancelledError:
                break
            except Exception as e:
                self._connected.clear()
                self._ws = None
                if self._stop_event.is_set():
                    break
                logger.warning(
                    "WS feed disconnected: %s — reconnecting in %.1fs",
                    e, self._backoff_s,
                )
                await asyncio.sleep(self._backoff_s)
                self._backoff_s = min(self._backoff_s * 2, MAX_BACKOFF_S)

        self._connected.clear()
        self._ws = None

    async def _send_subscribe(self, token_ids: list[str]) -> None:
        """Suscribirse a token_ids con custom_feature_enabled=True.

        Esto activa best_bid_ask y market_resolved en el mismo canal,
        eliminando la necesidad de un segundo WS para detección rápida.
        """
        if self._ws is None:
            return
        msg = {
            "assets_ids": token_ids,
            "type": "market",
            "custom_feature_enabled": True,
        }
        try:
            await self._ws.send(json.dumps(msg))
            logger.info("WS subscribed to %d tokens (custom_feature_enabled)", len(token_ids))
        except Exception as e:
            logger.warning("WS subscribe failed: %s", e)

    def _handle_message(self, msg: Any) -> None:
        """Process a WS message."""
        if not isinstance(msg, dict):
            if isinstance(msg, list):
                for m in msg:
                    self._handle_message(m)
            return

        event_type = msg.get("event_type", "")

        if event_type == "book":
            self._handle_book_snapshot(msg)
        elif event_type == "price_change":
            self._handle_price_change(msg)
        elif event_type == "best_bid_ask":
            self._handle_best_bid_ask(msg)
        elif event_type == "market_resolved":
            self._handle_market_resolved(msg)
        elif event_type == "tick_size_change":
            pass
        elif event_type == "last_trade_price":
            # Polymarket envía esto muy a menudo; no lo usamos, no loguear para no inflar logs
            pass
        elif "market" in str(msg.get("type", "")):
            pass
        else:
            logger.debug("WS unknown event: %s", event_type or str(msg)[:80])

    def _handle_book_snapshot(self, msg: dict) -> None:
        """Replace entire book for an asset with fresh snapshot."""
        asset_id = msg.get("asset_id", "")
        if not asset_id:
            return

        bids = msg.get("bids", [])
        asks = msg.get("asks", [])

        self._books[asset_id] = {
            "bids": self._normalize_levels(bids),
            "asks": self._normalize_levels(asks),
        }
        self._last_update_ts[asset_id] = time.time()
        _now = time.time()
        _key = f"book_{asset_id}"
        if _now - self._last_debug_ts.get(_key, 0) >= self._debug_log_interval_s:
            self._last_debug_ts[_key] = _now
            logger.debug(
                "WS book snapshot: %s — %d bids, %d asks",
                asset_id[:12], len(bids), len(asks),
            )

    def _handle_price_change(self, msg: dict) -> None:
        """Apply incremental price_change updates to cached book."""
        changes = msg.get("price_changes", msg.get("changes", []))
        if not isinstance(changes, list):
            return

        for change in changes:
            asset_id = change.get("asset_id", "")
            if not asset_id:
                continue

            if asset_id not in self._books:
                self._books[asset_id] = {"bids": [], "asks": []}

            book = self._books[asset_id]
            price = change.get("price", "")
            size = change.get("size", "0")
            side = change.get("side", "").upper()

            if not price:
                continue

            if side == "BUY":
                self._update_level(book["bids"], price, size)
            elif side == "SELL":
                self._update_level(book["asks"], price, size)

            self._last_update_ts[asset_id] = time.time()

    @staticmethod
    def _normalize_levels(levels: list) -> list:
        """Normalize book levels to [{"price": str, "size": str}]."""
        result = []
        for lvl in levels:
            if isinstance(lvl, dict):
                result.append({
                    "price": str(lvl.get("price", "")),
                    "size": str(lvl.get("size", "0")),
                })
        return result

    @staticmethod
    def _update_level(levels: list, price: str, size: str) -> None:
        """Update or insert a price level. Remove if size is 0."""
        price_str = str(price)
        size_float = float(size) if size else 0.0

        for i, lvl in enumerate(levels):
            if lvl["price"] == price_str:
                if size_float <= 0:
                    levels.pop(i)
                else:
                    lvl["size"] = str(size)
                return

        if size_float > 0:
            levels.append({"price": price_str, "size": str(size)})

    def _handle_best_bid_ask(self, msg: dict) -> None:
        """Cachea best_bid y best_ask directamente del push (sin IDLE_TIMEOUT).

        Este evento llega cada vez que cambia el mejor precio en el libro, lo que
        garantiza que check_bail_out siempre tenga el precio más reciente aunque
        el libro CLOB completo esté stale.
        """
        asset_id = msg.get("asset_id", "")
        if not asset_id:
            return
        try:
            ask_raw = msg.get("best_ask")
            bid_raw = msg.get("best_bid")
            _now = time.time()
            if ask_raw is not None:
                ask = float(ask_raw)
                if ask > 0:
                    self._best_ask[asset_id] = ask
            if bid_raw is not None:
                bid = float(bid_raw)
                if bid > 0:
                    self._best_bid[asset_id] = bid
            self._best_ts[asset_id] = _now  # registrar cuándo se recibió
            # También actualiza el timestamp para evitar expiración del libro
            self._last_update_ts[asset_id] = _now
            _key = f"bba_{asset_id}"
            if _now - self._last_debug_ts.get(_key, 0) >= self._debug_log_interval_s:
                self._last_debug_ts[_key] = _now
                logger.debug(
                    "WS best_bid_ask: %s bid=%.3f ask=%.3f",
                    asset_id[:12],
                    self._best_bid.get(asset_id, 0),
                    self._best_ask.get(asset_id, 0),
                )
        except (TypeError, ValueError) as e:
            logger.warning("WS best_bid_ask parse error: %s", e)

    def _handle_market_resolved(self, msg: dict) -> None:
        """Dispara on_market_resolved cuando un mercado cierra.

        Permite al bot hacer redeem inmediatamente sin esperar el ciclo de polling.
        msg contiene: market (condition_id), winning_asset_id, slug, etc.
        """
        condition_id = msg.get("market", "")
        winning_asset_id = msg.get("winning_asset_id", "")
        slug = msg.get("slug", "")
        logger.info(
            "WS market_resolved: condition=%s slug=%s winner=%s",
            condition_id[:12] if condition_id else "?",
            slug,
            winning_asset_id[:12] if winning_asset_id else "?",
        )
        if self.on_market_resolved and condition_id:
            try:
                self.on_market_resolved(condition_id, winning_asset_id)
            except Exception as e:
                logger.warning("on_market_resolved callback error: %s", e)
