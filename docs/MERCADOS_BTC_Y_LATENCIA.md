# Mercados BTC 15m/5m, estructura y latencia (Polymarket)

Documentación interna: cómo operamos en **bitcoin-15min** y **bitcoin-5m**, estructura de los mercados, rumores sobre el delay de 500ms, y qué podemos hacer.

---

## 1. Mercados en los que tradeamos

### 1.1 BTC 15 minutos (`place_45.py`)

| Concepto | Valor |
|----------|--------|
| **Slug** | `btc-updown-15m-{ts}` donde `ts` = **inicio** del intervalo de 15 min (epoch Unix) |
| **Ancla de tiempo** | `REF_15M = 1771268400` — todos los mercados alineados a intervalos de 900 s |
| **Ciclo del bot** | ~5 s (`asyncio.sleep(5)`) |
| **Precio de entrada** | 45c (0.45) en UP y en DOWN — órdenes **limit BUY** (somos **maker** al colocar) |
| **Bail-out** | Si un lado > 72c y el otro sin fill → **SELL** al mejor bid (ahí somos **taker**) |
| **API** | Gamma: `https://gamma-api.polymarket.com/events?slug=btc-updown-15m-{ts}` |
| **Libro** | WebSocket `wss://ws-subscriptions-clob.polymarket.com/ws/market` para best ask en tiempo real (bail-out y log) |

**Estructura de timestamps (15m):**

- `next_market_timestamps(now)` devuelve `[actual, siguiente, siguiente+1]` en epoch.
- Mercado "actual" = el que empezó hace ≤15 min; "siguiente" = el que empieza en el próximo 15m.
- Slug = inicio del intervalo (ej. `btc-updown-15m-1771410600`).

### 1.2 BTC 5 minutos (`place_45_5m.py`)

| Concepto | Valor |
|----------|--------|
| **Slug** | `btc-updown-5m-{ts}` con intervalos de **300 s** (5 min) |
| **Ancla** | `REF_EPOCH = 1771268400` (mismo origen, paso 300) |
| **Precio** | 45c igual que 15m |
| **Exposición** | Hasta 3 mercados (resuelven en 5 min); 5m es más frecuente que 15m |

Misma lógica que 15m: Gamma API, WebSocket para libro, limit BUY @ 45c, bail-out @ 72c, redeem vía relayer.

---

## 2. Estructura del precio BTC (percentiles, gráficas, “árbol”)

- **Ventana corta (5m/15m):** el resultado “UP”/“DOWN” depende del precio de BTC al cierre del intervalo. Se suele modelar con volatilidad realizada (log-returns) y, en algunos análisis, con dinámicas tipo Brownian bridge (probabilidad binaria en función del tiempo restante y la volatilidad).
- **Percentiles:** útiles para ver rangos típicos de movimiento en 5m/15m (p.ej. p10/p50/p90 del |Δ precio|). No está implementado en este repo; se podría añadir un script que descargue velas 5m/15m (Binance/CoinMetrics) y calcule percentiles históricos para comparar con la volatilidad actual.
- **“Árbol”:** conceptualmente es un árbol de resultados (precio sube/baja en cada intervalo). Nuestro bot no modela árbol explícito; opera precio fijo 45c y bail-out 72c.
- **Documentación externa:** TradingView (Polymarket 15m BTC probability), CoinMetrics (realized volatility), Bitcoinity (volatilidad). Para “entender al máximo” la gráfica convendría:
  - Definir ventana (5m o 15m).
  - Calcular volatilidad realizada y percentiles de movimiento.
  - Opcional: comparar probabilidad implícita del mercado (precio UP/DOWN) con una estimación basada en precio spot + volatilidad.

---

## 3. ¿Existió un “500ms taker delay” y qué pasó?

### 3.1 Lo que se dice (rumor)

- **Rumor:** Polymarket habría quitado un “speed bump” de **500ms** para órdenes **taker** en mercados cripto, sin anuncio ni changelog.
- Ese delay **nunca estuvo documentado oficialmente**; solo aparecía referenciado en código/repos de terceros (p.ej. OpenClaw).
- Consecuencias que se comentan:
  - **Takers / bots agresivos:** ejecución más rápida si tu latencia es buena.
  - **Makers / liquidity:** más riesgo de ser “picked off” si no actualizas quotes constantemente.
  - **Arbitraje:** ventana ~500ms más rápida; gana quien tenga menor latencia.

### 3.2 Lo que sí está documentado (2025–2026)

- **Taker fees en mercados cripto cortos:** Polymarket introdujo **comisiones solo para taker** en mercados de 15 min (y contexto similar para 5m), para reducir arbitraje por latencia y actividad HFT. Las fees pueden ser dinámicas (pico ~3% cerca de 50/50, menores en extremos).
- **Latencia en el cliente:** En GitHub (Polymarket/clob-client y py-clob-client) hay reportes de que `postOrders` puede tardar **>500–700 ms**, haciendo que las órdenes lleguen al book tarde y aumentando el riesgo de fills desbalanceados. No hay soporte oficial para timeout/abort en el cliente.
- **Libro vs precio:** Se ha reportado que `/get_order_book` y `/book` a veces devuelven datos desactualizados (ej. 0.99/0.01); el endpoint de precio y el WebSocket suelen ser más fiables para latencia.

### 3.3 Conclusión breve

- **No se puede confirmar** si hubo un delay fijo de 500ms en servidor ni si se eliminó; no hay documentación oficial.
- **Sí está claro:** (1) hay preocupación por latencia de ejecución (500–700ms en el cliente), (2) hay fees taker en mercados cripto cortos, (3) la velocidad sigue importando para quien hace órdenes agresivas (taker).

---

## 4. Cómo encajamos nosotros (place_45 / place_45_5m)

- **Al colocar órdenes:** Limit BUY @ 45c → somos **maker**. Un “taker delay” de 500ms en servidor no nos afectaría al **colocar**; sí podría afectar a quien nos cruce.
- **Al hacer bail-out:** SELL al mejor bid → cruzamos con liquidez existente → somos **taker**. Ahí:
  - Cualquier delay menor (rumor de quitar 500ms) nos beneficia (salida más rápida).
  - Las **taker fees** sí nos afectan (pagamos fee en esa venta).
- **Latencia de nuestro flujo:**
  - Ciclo cada **5 s** (15m) o equivalente en 5m.
  - WebSocket para best ask (bail-out) y best bid (venta).
  - `post_order` sin timeout/abort; si el servidor tarda 500–700ms, la orden llega tarde y el precio puede haber cambiado.

---

## 5. Checklist: mercados BTC, latencia y mejoras

### Mercados y estructura

- [ ] **Documentar anclas** — `REF_15M` y `REF_EPOCH` están en código; tener nota de si Polymarket cambia el esquema de slugs.
- [ ] **Gamma API** — Si añaden nuevos mercados (ej. 1m), decidir si los soportamos (slug, intervalo).
- [ ] **Percentiles/volatilidad** — Script opcional: descargar velas 5m/15m (Binance/API), calcular percentiles de |Δ precio| y volatilidad realizada; comparar con periodo actual.
- [ ] **Gráficas** — Herramientas externas (TradingView, Bitcoinity) para revisar estructura de velas y volatilidad cuando duden las condiciones.

### Latencia y ejecución

- [ ] **Confirmar si el 500ms existió** — Buscar en repos oficiales Polymarket (clob-client, docs) y en changelogs; dejar anotado “no confirmado” si no hay nada.
- [ ] **Medir latencia real** — En entorno de test: timestamp antes de `post_order` y después de respuesta; registrar p50/p95 (ej. en logs o métrica interna).
- [ ] **WebSocket vs REST para libro** — Ya usamos WS para best ask/bid; evitar depender de REST `/book` para decisiones en tiempo real.
- [ ] **Timeout en post_order** — Si py-clob-client o la API permiten timeout/abort, valorar usarlo para no esperar 500–700ms cuando el mercado ya cambió.
- [ ] **Taker fees** — Tener en cuenta fees en bail-out (SELL al bid); si suben, revisar umbral 72c y si sigue siendo rentable.

### Estrategia y riesgo

- [ ] **Maker vs taker** — Nuestra entrada es maker (45c); salida bail-out es taker. Revisar si en algún momento queremos ser más agresivos (taker) en entrada y qué implica en fees y latencia.
- [ ] **Actualización de órdenes** — Si en el futuro hacemos “update quotes constantly” tipo market maker, diseñar con latencia y fees en mente.
- [ ] **Fuentes de precio** — Para estudios (percentiles, “fair value”): definir una fuente (Binance, CoinMetrics, etc.) y mantenerla consistente.

### Operativa

- [ ] **Logs** — Opcional: log de “order sent at / order confirmed at” para medir latencia por orden.
- [ ] **Alertas** — Si muchas órdenes fallan o tardan >1s, alerta (Telegram o log destacado).
- [ ] **Docs oficiales** — Revisar periódicamente Polymarket (blog, docs, GitHub) por cambios en fees, latencia o “speed bumps”.

---

## 6. Referencias rápidas

- **Nuestro código:** `scripts/place_45.py` (15m), `scripts/place_45_5m.py` (5m), `src/bot/ws_book_feed.py` (WebSocket libro).
- **Polymarket CLOB:** `https://clob.polymarket.com`, Gamma `https://gamma-api.polymarket.com`.
- **GitHub:** Polymarket/clob-client (issue #244 latencia/abort), py-clob-client (issue #180 book vs price).
- **Fees / noticias:** Polymarket taker fees 15m crypto (2026), artículos sobre latency arbitrage en short-term crypto.
