# place_45_5m y place_45 — Resiliencia de API

- **place_45_5m** y **place_45** comparten el mismo patrón de resiliencia (pre-fetch fee, retry cancel, retry checks, one-side retry). Cada script usa sus propias variables de entorno (PLACE_45_5M_* vs PLACE_45_*).
- **Menos 429 en relayer (5m)**: por defecto `MAX_REDEEMS_PER_RUN=5` y `RELAYER_DELAY_BETWEEN_REDEEMS=3` s (env `PLACE_45_5M_MAX_REDEEMS_PER_RUN`, `PLACE_45_5M_RELAYER_DELAY_BETWEEN_REDEEMS` o `RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS`). 0 = sin límite / sin delay.

---

## 1. Colocación de órdenes (BUY UP + BUY DN)

| Qué | Dónde | Comportamiento |
|-----|--------|----------------|
| **Pre-fetch fee** | Antes de `gather(place_order UP, place_order DN)` | Se obtienen `fee_up` y `fee_dn` en paralelo con `asyncio.to_thread(get_fee_rate_bps, ...)`. Las dos patas usan fee ya obtenida; no se llama a fee dentro de cada `place_order`. |
| **place_order(..., fee_bps=...)** | `place_order` | Parámetro opcional. Si se pasa, no se llama a `get_fee_rate_bps` dentro → menos fallos/retrasos en una pata. |
| **Retry one-side** | Tras `placed == 1` | Se obtiene `failed_fee_bps` y se llama `place_order(..., fee_bps=failed_fee_bps)`. Si falla, se llama a `cancel_market_orders` (con su propio retry). |
| **place_order interno** | 3 intentos | Hasta 3 intentos por orden con backoff en errores de red/429/timeout. |

---

## 2. Venta (bail: SELL al bid)

| Qué | Dónde | Comportamiento |
|-----|--------|----------------|
| **Fee** | `sell_at_bid` | Se llama `get_fee_rate_bps(token_id, client)` (con reintentos y timeout en `fee_rate.py`). No hay pre-fetch porque es una sola orden. |
| **Precio** | `_do_bail` → `sell_at_bid(..., ws_bid=ws_b)` | Se usa el bid del WS; no se hace REST `get_order_book` cuando hay dato. |

---

## 3. Llamadas API genéricas

| API | Resiliencia |
|-----|-------------|
| **get_fee_rate_bps** (fee_rate.py) | Timeout 3 s, hasta 3 intentos (timeout/5xx/ConnectError). Caché 2 min. |
| **get_market_info** (Gamma) | 3 intentos, espera 1s/2s entre reintentos; captura ConnectError. |
| **cancel_market_orders** | 2 intentos; en timeout/connection/429 hace 1 reintento tras 0.5 s. |
| **_get_live_orders + get_collateral_balance_allowance** | Reintento 1 vez (0.5 s) en "request"/"timeout"/"connection" para no saltar mercado por un fallo puntual. |

---

## 4. place_45 (15m) — misma resiliencia

En **place_45** está replicado el mismo patrón que en 5m (sin afectar al código de 5m):

- **Pre-fetch fee** antes de `gather(place_order UP, place_order DN)` y `place_order(..., fee_bps=...)`.
- **Retry one-side**: si solo se coloca una pata, retry de la fallida; si falla, cancel de la colocada (con retry en cancel).
- **cancel_market_orders**: 2 intentos (reintento a los 0.5 s en timeout/connection/429).
- **get_market_info**: 3 intentos, esperas 1s/2s, ConnectError.
- **Checks** (get_orders + get_collateral): reintento 1 vez (0.5 s) en request/timeout/connection.

## 5. copy_trader / telegram_bot

- Solo usan el módulo `fee_rate` (reintentos y timeout); sin pre-fetch ni retry extra en cancel/checks.
