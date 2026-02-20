# APIs y feeds de Polymarket — Referencia completa

Documentación de todas las fuentes de datos usadas por los bots `place_45` y `place_45_5m`, incluyendo endpoints, estructura de mensajes, latencia y cómo se integran en el sistema de bail-out.

---

## Índice

1. [Mapa de fuentes de datos](#1-mapa-de-fuentes-de-datos)
2. [Gamma API (REST)](#2-gamma-api-rest)
3. [CLOB REST API](#3-clob-rest-api)
4. [CLOB WebSocket — Market Channel](#4-clob-websocket--market-channel)
5. [RTDS — Real-Time Data Socket](#5-rtds--real-time-data-socket)
6. [Integración en el bail-out multicapa](#6-integración-en-el-bail-out-multicapa)
7. [Latencias comparadas](#7-latencias-comparadas)
8. [Implementación en el código](#8-implementación-en-el-código)
9. [Troubleshooting](#9-troubleshooting)

---

## 1. Mapa de fuentes de datos

```
┌────────────────────────────────────────────────────────────────────┐
│ POLYMARKET                                                         │
│                                                                    │
│  Gamma API (REST)           CLOB API (REST)                        │
│  gamma-api.polymarket.com   clob.polymarket.com                    │
│  └─ descubrir mercados      └─ órdenes, balance, redeem            │
│  └─ obtener token IDs                                              │
│  └─ verificar cierre                                               │
│                                                                    │
│  CLOB WS Market Channel     RTDS                                   │
│  ws-subscriptions-clob...   ws-live-data.polymarket.com            │
│  └─ book snapshot           └─ crypto_prices (Binance BTC/USD)     │
│  └─ price_change delta      └─ crypto_prices_chainlink (oráculo)   │
│  └─ best_bid_ask push ●     └─ comments (no usado)                 │
│  └─ market_resolved push ●                                         │
│                                                                    │
│  ● = activado con custom_feature_enabled=true (desde feb 2026)     │
└────────────────────────────────────────────────────────────────────┘
```

**Cómo fluye la información en el bot:**

```
Gamma API → get_market_info(slug) → up_token, dn_token, conditionId
                                         │
                            ┌────────────┴────────────┐
                            │                         │
                    WS Book Feed              RTDS BTC Feed
                    (precios token)          (precio BTC real)
                            │                         │
                    best_bid_ask push        best_price()
                            │                         │
                            └────────────┬────────────┘
                                         │
                                 check_bail_out()
                                 [BAIL-BTC] o [BAIL-OUT]
                                         │
                              market_resolved push
                                         │
                                 try_redeem_all()  ← inmediato
```

---

## 2. Gamma API (REST)

**Base URL:** `https://gamma-api.polymarket.com`

### 2.1 Obtener un mercado por slug

```http
GET /events?slug=btc-updown-15m-{ts}
```

**Respuesta relevante:**

```json
[{
  "markets": [{
    "question": "Will BTC go UP from 1:45PM–2:00PM ET?",
    "conditionId": "0x311d0c4b...",
    "clobTokenIds": "[\"token_up_id\", \"token_dn_id\"]",
    "closed": false,
    "outcomePrices": "[\"0.0\", \"1.0\"]",
    "volumeNum": 156234.50,
    "negRisk": false
  }]
}]
```

**Campos clave:**

| Campo | Tipo | Uso |
|-------|------|-----|
| `conditionId` | string hex | Identificador para redeem y market_resolved |
| `clobTokenIds` | JSON string → [up, dn] | Token IDs para suscribirse al WS y colocar órdenes |
| `closed` | bool | Si True, el mercado resolvió → intentar redeem |
| `outcomePrices` | JSON string → [p_up, p_dn] | Precio final (0.0/1.0 o valores intermedios) |
| `volumeNum` | float | Volumen en USD → para estimar p_both_fill |

**Nota importante:** `outcomePrices` y `clobTokenIds` vienen como **strings JSON** (no como listas), hay que parsearlos con `json.loads()`.

### 2.2 Estructura de slugs

Los slugs de los mercados BTC siguen el patrón:

```
btc-updown-15m-{ts}   donde ts = epoch Unix (múltiplo de 900 s)
btc-updown-5m-{ts}    donde ts = epoch Unix (múltiplo de 300 s)
```

La âncla de referencia es `REF_15M = 1771268400` (múltiplo conocido de 900).

Para generar todos los slugs de los últimos N días:
```python
ts = REF_15M
while ts < now - N_days * 86400:
    ts += 900
while ts < now:
    yield f"btc-updown-15m-{ts}"
    ts += 900
```

### 2.3 Límites y comportamiento

- Sin autenticación requerida
- Rate limit: ~60 req/min (no documentado oficialmente)
- Devuelve `[]` (lista vacía) si el slug no existe aún (mercado futuro)
- Devuelve `404` si el slug nunca existió
- Timeout recomendado: 5–8 segundos (`PLACE_45_GAMMA_HTTP_TIMEOUT=5`)

---

## 3. CLOB REST API

**Base URL:** `https://clob.polymarket.com`

Autenticado con API key derivada de la clave privada.

### 3.1 Endpoints principales

| Endpoint | Método | Uso |
|----------|--------|-----|
| `/order` | POST | Colocar orden limit |
| `/orders` | GET | Listar órdenes activas |
| `/orders/{id}` | DELETE | Cancelar orden |
| `/balance-allowance` | GET | Balance USDC + allowance CLOB |
| `/positions` | GET | Posiciones actuales |
| `/redeem` | POST | Redeem (solo si no hay relayer) |

### 3.2 Colocar una orden limit (maker)

```python
order = {
    "tokenID": up_token_id,
    "price": 0.45,
    "size": 100,        # shares (en USDC cents)
    "side": "BUY",
    "orderType": "GTC", # Good Till Cancelled
}
client.create_order(order)
```

**Nota:** el precio 0.45 como maker significa que la orden se coloca en el libro y **espera** a que alguien la cruce. No se ejecuta inmediatamente.

### 3.3 Allowance y balance

```python
clob_bal, clob_allow = get_collateral_balance_allowance(client)
```

- `clob_bal`: USDC.e disponible para órdenes en el CLOB (debe estar depositado en Polymarket)
- `clob_allow`: allowance aprobada para que el CLOB opere tus tokens

**CTF Allowance** (para sell/bail-out): distinto del CLOB allowance. Se aprueba una vez con `approve_allowance.py`. Sin CTF allowance, las ventas fallan con `not enough allowance`.

---

## 4. CLOB WebSocket — Market Channel

**Endpoint:** `wss://ws-subscriptions-clob.polymarket.com/ws/market`

### 4.1 Suscripción

```json
{
  "assets_ids": ["token_up_id", "token_dn_id"],
  "type": "market",
  "custom_feature_enabled": true
}
```

> `custom_feature_enabled: true` activa `best_bid_ask` y `market_resolved`. **Sin esto, estos eventos no llegan.**

### 4.2 Tipos de mensaje

#### `book` — snapshot completo

Llegada: al suscribirse y después de cada trade.

```json
{
  "event_type": "book",
  "asset_id": "token_id",
  "bids": [{"price": "0.44", "size": "150"}, ...],
  "asks": [{"price": "0.46", "size": "200"}, ...],
  "timestamp": "1771268400000"
}
```

#### `price_change` — delta incremental

Llegada: cuando una orden se coloca o cancela.

```json
{
  "event_type": "price_change",
  "price_changes": [{
    "asset_id": "token_id",
    "price": "0.45",
    "size": "100",
    "side": "BUY",
    "best_bid": "0.45",
    "best_ask": "0.47"
  }],
  "timestamp": "1771268401000"
}
```

#### `best_bid_ask` — push directo (custom_feature)

Llegada: cada vez que cambia el mejor bid o ask.

```json
{
  "event_type": "best_bid_ask",
  "asset_id": "token_up_id",
  "best_bid": "0.44",
  "best_ask": "0.46",
  "spread": "0.02",
  "timestamp": "1771268402000"
}
```

**Ventaja sobre `book`:** no necesita reconstruir el libro completo. El precio llega directamente y se cachea en `_best_ask[asset_id]` sin expirar, garantizando que `get_best_ask()` siempre tenga el precio más reciente aunque el libro esté idle.

#### `market_resolved` — cierre de mercado (custom_feature)

Llegada: cuando el oráculo Chainlink resuelve el mercado.

```json
{
  "event_type": "market_resolved",
  "market": "0x311d0c4b...",
  "winning_asset_id": "token_dn_id",
  "winning_outcome": "No",
  "slug": "btc-updown-15m-1771268400",
  "timestamp": "1771269300000"
}
```

**Uso en el bot:** dispara `_on_market_resolved()` que marca el mercado como cerrado y activa `_redeem_now_flag` para redeem inmediato en el siguiente ciclo (sin esperar `REDEEM_INTERVAL`).

#### `tick_size_change` — cambio de tick

Llegada: cuando el precio supera 0.96 o cae bajo 0.04 (el tick mínimo cambia de 0.01 a 0.001). Indicador de mercado cerca de resolución.

### 4.3 Mantenimiento de la conexión

```
→ PING   (cada 10 s, texto plano)
← PONG   (respuesta del servidor)
```

Si no se envía PING en 10 s, el servidor cierra la conexión.

### 4.4 IDLE_TIMEOUT_S

`WSBookFeed` invalida el libro si no llegan updates en 15 s (`IDLE_TIMEOUT_S`). Con `custom_feature_enabled`, esto ya no es crítico porque:

1. `best_bid_ask` llega con cada cambio de precio → `_last_update_ts` se renueva
2. `_best_ask` se mantiene en caché **sin expirar** → `get_best_ask()` nunca devuelve `None` por stale

---

## 5. RTDS — Real-Time Data Socket

**Endpoint:** `wss://ws-live-data.polymarket.com`

Servicio separado del CLOB, orientado a analytics y dashboards. Implementado en `src/bot/ws_btc_price_feed.py`.

### 5.1 Diferencias con el CLOB WS

| | CLOB WS | RTDS |
|-|---------|------|
| Datos | Libro de órdenes Polymarket | Precios crypto externos |
| PING | Cada 10 s | Cada **5 s** |
| Suscripción | assets_ids | topic/type/filters |
| Unsubscribe | No soportado (reconectar) | Soportado dinámicamente |

### 5.2 Suscripción

```json
{
  "action": "subscribe",
  "subscriptions": [
    {
      "topic": "crypto_prices",
      "type": "update",
      "filters": "btcusdt"
    },
    {
      "topic": "crypto_prices_chainlink",
      "type": "*",
      "filters": "{\"symbol\":\"btc/usd\"}"
    }
  ]
}
```

### 5.3 Canal `crypto_prices` — Binance

Precio BTC/USD en tiempo real desde **Binance spot**. Frecuencia: tick a tick (~1 vez/segundo).

```json
{
  "topic": "crypto_prices",
  "type": "update",
  "timestamp": 1771268400000,
  "payload": {
    "symbol": "btcusdt",
    "timestamp": 1771268399876,
    "value": 94532.50
  }
}
```

**Símbolos disponibles (Binance):** `btcusdt`, `ethusdt`, `solusdt`, `xrpusdt`

**Latencia:** ~100–500 ms desde el precio real de Binance. Es el dato más fresco disponible en este ecosistema.

### 5.4 Canal `crypto_prices_chainlink` — Chainlink Oracle

Precio BTC/USD del **oráculo Chainlink** que Polymarket usa para resolver los mercados 15m y 5m. Este es el precio que **determina quién gana** en cada mercado.

```json
{
  "topic": "crypto_prices_chainlink",
  "type": "update",
  "timestamp": 1771268400000,
  "payload": {
    "symbol": "btc/usd",
    "timestamp": 1771268398000,
    "value": 94530.00
  }
}
```

**Símbolos disponibles (Chainlink):** `btc/usd`, `eth/usd`, `sol/usd`, `xrp/usd`

**Latencia Chainlink:** ~1–5 s (Chainlink agrega precios de múltiples DEXs/CEXs y publica en Polygon cada pocos segundos).

**Nota API key:** Polymarket ofrece una API key patrocinada para traders activos en mercados 15m. Sin key, el canal `crypto_prices_chainlink` puede tener datos limitados. Formulario: `https://pm-ds-request.streams.chain.link/`

### 5.5 Prioridad de precio en el feed BTC

```python
def best_price(self) -> Optional[float]:
    cl = self.get_chainlink()    # Chainlink primero (oráculo real)
    if cl is not None:
        return cl
    return self.get_price()      # Binance como fallback
```

Se prefiere Chainlink porque es la fuente definitiva de resolución. Si no hay datos Chainlink (sin key o desconectado), se usa Binance que llega más rápido y con menor lag.

### 5.6 Mantenimiento de la conexión

```
→ PING   (cada 5 s — más frecuente que el CLOB WS)
```

El servidor cierra si no recibe PING en ~10 s.

---

## 6. Integración en el bail-out multicapa

### 6.1 Flujo completo por ciclo del bot

```python
# Cada ciclo (~5 s)
await check_bail_out(client, ws_feed, past_markets, btc_feed)

def check_bail_out(client, ws_feed, past_markets, btc_feed):
    for ts, info in past_markets.items():
        # --- Señal 1: RTDS BTC price (más adelantada) ---
        if btc_feed and BAIL_BTC_PCT > 0:
            btc_open = info["btc_open_price"]   # guardado al colocar órdenes
            btc_now  = btc_feed.best_price()    # Chainlink > Binance
            pct_move = (btc_now - btc_open) / btc_open * 100

            if tengo_UP y pct_move <= -BAIL_BTC_PCT:
                → [BAIL-BTC] Sell UP inmediato

            if tengo_DN y pct_move >= +BAIL_BTC_PCT:
                → [BAIL-BTC] Sell DN inmediato

        # --- Señal 2: CLOB best_bid_ask (libro de órdenes) ---
        up_ask = ws_feed.get_best_ask(up_token)   # usa _best_ask cache
        dn_ask = ws_feed.get_best_ask(dn_token)

        if dn_ask > BAIL_PRICE y no tengo DN y tengo UP:
            → [BAIL-OUT] Sell UP
        if up_ask > BAIL_PRICE y no tengo UP y tengo DN:
            → [BAIL-OUT] Sell DN
```

### 6.2 ¿Por qué la señal BTC es más adelantada?

Secuencia temporal cuando BTC sube bruscamente:

```
t=0   BTC sube en Binance: $94,000 → $94,500 (+0.53%)
t=0.2 RTDS recibe el update → btc_feed.best_price() = $94,500
t=0.2 [BAIL-BTC] se dispara si BAIL_BTC_PCT=0.5% y tenemos DN
t=1   Traders de Polymarket reprician el libro
t=2   CLOB WS envía best_bid_ask: UP ask = 0.68 (sube)
t=5   CLOB WS envía best_bid_ask: UP ask = 0.73 (supera 0.72)
t=5   [BAIL-OUT] se dispararía (si BAIL-BTC no lo hizo antes)
```

La señal BTC adelanta la señal CLOB en **3–5 segundos**. En ese tiempo, el precio de recuperación de la leg perdedora puede caer varios puntos.

### 6.3 Precio de apertura BTC

El precio BTC se captura en el momento de colocar las órdenes:

```python
_btc_open = btc_feed.best_price()
past_markets[ts] = {
    "btc_open_price": _btc_open,   # e.g. 94000.00
    ...
}
```

Si el feed BTC no está conectado al abrir (`_btc_open = None`), la señal BAIL-BTC se desactiva para ese mercado (solo opera BAIL-OUT).

---

## 7. Latencias comparadas

| Fuente | Dato | Latencia típica | Frescura para bail |
|--------|------|-----------------|-------------------|
| RTDS Binance | BTC/USD spot | 100–500 ms | ★★★★★ Mejor |
| RTDS Chainlink | BTC/USD oracle | 1–5 s | ★★★★☆ Muy buena |
| CLOB best_bid_ask | Ask token UP/DN | 200 ms – 2 s | ★★★☆☆ Buena |
| CLOB book snapshot | Libro completo | 200 ms – 5 s | ★★☆☆☆ Lenta (stale 15 s) |
| Gamma API REST | Cierre mercado | ~1–3 s polling | ★☆☆☆☆ Solo para fallback |

**Conclusión de diseño:** el bail-out multicapa aprovecha cada fuente en su punto óptimo:
- RTDS para la **señal más temprana** (movimiento real de BTC)
- `best_bid_ask` push para la señal del **libro de órdenes** sin reconstruirlo
- `market_resolved` para el **trigger de redeem** sin polling

---

## 8. Implementación en el código

### `src/bot/ws_book_feed.py`

Clase `WSBookFeed`:

| Método/Atributo | Descripción |
|-----------------|-------------|
| `start(token_ids)` | Conecta y suscribe con `custom_feature_enabled=True` |
| `subscribe(token_ids)` | Añade tokens a la suscripción existente |
| `get_best_ask(token_id)` | Primero `_best_ask[id]` (caché directa), luego libro |
| `get_best_bid(token_id)` | Primero `_best_bid[id]`, luego libro |
| `get_book(token_id)` | Libro completo (expira en 15 s) |
| `on_market_resolved` | Callback `(condition_id, winning_asset_id) → None` |
| `_best_ask` | Dict — caché directa de best ask (sin expirar) |
| `_best_bid` | Dict — caché directa de best bid (sin expirar) |
| `_handle_best_bid_ask()` | Handler del evento `best_bid_ask` |
| `_handle_market_resolved()` | Handler del evento `market_resolved` |

### `src/bot/ws_btc_price_feed.py`

Clase `WSBtcPriceFeed`:

| Método/Atributo | Descripción |
|-----------------|-------------|
| `start()` | Conecta al RTDS y suscribe a Binance + Chainlink |
| `get_price(max_age_s=10)` | Último precio Binance (None si >10 s) |
| `get_chainlink(max_age_s=15)` | Último precio Chainlink (None si >15 s) |
| `best_price()` | Chainlink si disponible, sino Binance |
| `pct_move(base_price)` | % movimiento desde `base_price` |
| `is_btc_up(base_price, threshold_pct)` | True si BTC subió más del threshold |

### Variables `.env` relacionadas

| Variable | Default | Descripción |
|----------|---------|-------------|
| `PLACE_45_BAIL_PRICE` | `0.72` | Umbral ask ganador (señal CLOB) |
| `PLACE_45_BAIL_BTC_PCT` | `0.5` | Umbral % movimiento BTC (señal RTDS) |
| `PLACE_45_MIN_BAIL_BID` | `0.04` | Bid mínimo para bail sin warning de tardío |
| `PLACE_45_REDEEM_INTERVAL_SECONDS` | `60` | Intervalo polling de redeem (fallback si no hay market_resolved) |

---

## 9. Troubleshooting

### El bail nunca se dispara / siempre llega tarde

1. Verificar que el RTDS BTC feed está conectado: buscar `[BTC-FEED] Precio apertura BTC` en los logs al inicio de cada mercado
2. Si el feed no conecta: `[RTDS BTC feed no conectó en 8s]` → revisar conectividad a `wss://ws-live-data.polymarket.com`
3. Reducir `PLACE_45_BAIL_BTC_PCT` (p.ej. 0.3) para hacer la señal más sensible

### El book siempre está stale (get_best_ask devuelve None)

Con `custom_feature_enabled=True`, los `best_bid_ask` events renuevan el `_last_update_ts` y la caché `_best_ask` no expira. Si aún hay problemas:
1. Verificar `WS subscribed to N tokens (custom_feature_enabled)` en logs
2. Verificar que `custom_feature_enabled: true` está en el mensaje de suscripción

### market_resolved no dispara el redeem

1. Verificar `WS market_resolved recibido` en logs
2. Si no aparece: el bot usa el polling de fallback (REDEEM_INTERVAL=60 s) — no es un error, solo más lento

### RTDS Chainlink sin datos

Sin API key patrocinada de Chainlink, el canal puede no emitir datos en todos los mercados. El feed cae automáticamente a Binance (`best_price()` devuelve el precio Binance si Chainlink es None). Para obtener la API key: `https://pm-ds-request.streams.chain.link/`

### Errores de conexión WebSocket

Ambos `WSBookFeed` y `WSBtcPriceFeed` tienen reconexión automática con backoff exponencial (1s → 2s → 4s → ... → 15s/30s máx). No requieren intervención manual.
