# Velocidad máxima: APIs y configuraciones

Resumen de todas las llamadas, intervalos y timeouts que afectan a la velocidad. Qué está al máximo y qué se puede mejorar.

---

## place_45

| Config / Llamada | Actual | Máxima velocidad | Notas |
|------------------|--------|------------------|--------|
| **LOOP_INTERVAL_SECONDS** | 5 (env, min 0.25) | **0.25** | `PLACE_45_LOOP_INTERVAL_SECONDS=0.25` → ciclo cada 0,25 s. |
| **REDEEM_INTERVAL** | 60 s | **0** | `PLACE_45_REDEEM_INTERVAL_SECONDS=0` → intento de redeem cada ciclo. |
| **RELAYER_DELAY_BETWEEN_REDEEMS** | 0 | **0** | Sin delay entre redeems; riesgo 429 (relayer 25/min). |
| **Gamma API** (get_market_info) | httpx timeout **15** s | 10 s | Timeout más bajo = fallo más rápido si Gamma va lento. |
| **Redeem status poll** | **3 s** entre checks, 20× = 60 s max | 2 s | Fijo en código; bajar a 2 s confirma antes. |
| **WS (precios)** | Push en tiempo real + lectura cada ciclo | Ya máximo | No hay límite documentado; PING 10 s es el mínimo. |

---

## place_45_5m

| Config / Llamada | Actual | Máxima velocidad | Notas |
|------------------|--------|------------------|--------|
| **Bucle principal** | **sleep(3)** fijo | Configurable como place_45 | Ahora no tiene LOOP_INTERVAL; siempre 3 s. |
| Gamma, redeem poll, relayer | Igual que place_45 | Igual que arriba | Mismas mejoras posibles. |

---

## copy_trader

| Config / Llamada | Actual | Máxima velocidad | Notas |
|------------------|--------|------------------|--------|
| **FETCH_INTERVAL** | 0.5 (env, min 0.3) | **0.3** | `COPY_TRADER_FETCH_INTERVAL=0.3` → poll cada 0,3 s. Data API: 150–200 req/10 s, estamos bien. |
| **REDEEM_INTERVAL** | 900 s | 30 (mínimo en código) | Bajar a 30 si quieres comprobar redeem más a menudo. |
| **Positions API** | httpx timeout **15** s | 10 s | Igual que Gamma. |
| **Activity API** | httpx timeout **10** s | Ya bajo | OK. |
| **Redeem status poll** | **3 s** entre checks | 2 s | Mismo cambio que place_45. |

---

## arb_bot (arbitraje YES+NO)

| Config / Llamada | Actual | Máxima velocidad | Notas |
|------------------|--------|------------------|--------|
| **ARB_SCAN_INTERVAL_SECONDS** | 10 (env, min 5) | **5** | Ciclo cada 5 s; ventanas de arb suelen ser 2–15 s (doc/artículos). |
| **Gamma** | Cliente HTTP **persistente** (reutilizado) | Ya óptimo | `fetch_markets(..., http_client=gamma_client)` evita abrir/cerrar conexión cada ciclo. |
| **CLOB orderbooks** | Paralelo por mercado (`asyncio.gather`) | Ya óptimo | Un thread por mercado. |
| **Ejecución** | **post_orders** (batch de 2) | Ya óptimo | Una sola petición para YES + NO; doc Polymarket hasta 15 órdenes por request. |
| **Opciones/fee** | tick_size, neg_risk, fee_rate en **paralelo** (2 tokens) | Ya óptimo | `asyncio.gather(_get_options_and_fee yes, _get_options_and_fee no)`. |
| **ARB_COOLDOWN_SECONDS** | 60 | 0–30 | Evita re-ejecutar el mismo mercado; bajar si quieres más agresividad. |
| **ARB_GAMMA_HTTP_TIMEOUT** | 15 | 10 | Fallo más rápido si Gamma va lento. |

Referencias: [docs.polymarket.com](https://docs.polymarket.com) (CLOB create order, batch), artículos PolyCue/PolyTrack sobre arbitraje (ventanas 2–15 s, velocidad crítica).

---

## WebSocket (ws_book_feed.py)

| Config | Actual | Máxima velocidad | Notas |
|--------|--------|------------------|--------|
| **PING_INTERVAL_S** | 10 | **10** | Documentación Polymarket: mínimo 10 s. |
| **IDLE_TIMEOUT_S** | 60 | 30 | Si no llegan datos en 30 s, consideramos libro “stale” antes. |
| **connect timeout** | 5 s | 5 s | Razonable. |

---

## Otras APIs / scripts

| Origen | Llamada / timeout | Notas |
|--------|-------------------|--------|
| **redeem_onchain.py** | RPC timeout 15 s, wait_for_receipt 120 s | Necesario para la chain. |
| **polygon_rpc.py** | get_polygon_w3(timeout=12) | Por defecto 12 s. |
| **telegram_bot** | httpx 15 s, redeem subprocess 120 s | No crítico para velocidad de trading. |
| **redeem_manual_onchain** | httpx 30 s, delay 2 s entre redeems | Script manual; delay evita sobrecarga. |

---

## Límites de Polymarket (documentación oficial)

Fuente: [Polymarket – Rate Limits](https://docs.polymarket.com/api-reference/rate-limits). Throttling por ventana deslizante (Cloudflare); si te pasas, las peticiones se **retrasan/encolan**, no suelen devolver 429 de inmediato.

| Servicio | Límite | Notas |
|----------|--------|--------|
| **CLOB general** | 15.000 req/10 s | Health 100/10 s |
| **CLOB balance/allowance** | 200 req/10 s (GET), 50 (UPDATE) | Cache 8 s en el bot |
| **CLOB /book, /price, /midpoint** | 1.500 req/10 s cada uno | WS reduce uso de REST |
| **CLOB POST /order** | 3.500/10 s burst, 36.000/10 min sostenido | Suficiente para 1–2 bots |
| **Gamma** | 4.000 req/10 s; /events 500/10 s; /markets 300/10 s | get_market_info usa /events + cache 20 s |
| **Data API** | 1.000 req/10 s; /positions 150/10 s; /trades 200/10 s | |
| **Relayer /submit** | **25 req / 1 min** | Cuello de botella para redeem; 429 si te pasas |
| **WS** | PING mínimo 10 s (doc) | |

Con **LOOP_INTERVAL_SECONDS=0.25** (4 ciclos/s) y un solo bot 5m, el uso de CLOB/Gamma/Data está muy por debajo de estos límites. El único límite “estrecho” es el **relayer** (25 redeems/min).

---

## ¿El spam a la API puede bloquear y generar one-leg?

**Sí, en un caso concreto.** Si el CLOB devuelve **429 (rate limit)** y el fallo ocurre en la **segunda orden** (DOWN) después de que la primera (UP) ya se colocó:

1. El bot reintenta la segunda orden con backoff (2 s, 2.5 s). Durante esos ~4–5 s la primera orden puede **llenarse** en el libro.
2. Si UP llena antes de que podamos colocar DN, al final tenemos **one-leg** (solo UP). El bot intenta cancelar la orden de UP si DN falla, pero si UP ya no está LIVE (porque se llenó), el cancel no hace nada y la posición queda one-sided.

**Mitigaciones ya en el código:**

| Medida | Dónde | Efecto |
|--------|--------|--------|
| **ORDER_SIDES_DELAY (1.5 s)** | Entre UP y DN | Espacia las dos órdenes; menos pico de requests. |
| **Depth check (WS + REST)** | Antes de colocar | Si un lado tiene liquidez y el otro no, se salta el mercado. |
| **Backoff 429 (2 s, 2.5 s)** | place_order | No saturar el CLOB en reintentos. |
| **Cancel si solo 1 colocada** | Tras retry fallido | Si DN falla, se cancela UP; solo falla si UP ya llenó. |
| **Cachés (órdenes 3 s, balance 8 s, market 20 s)** | Loop | Menos llamadas por ciclo. |

**Recomendación:** mantener **LOOP_INTERVAL_SECONDS=3** y **ORDER_SIDES_DELAY_SECONDS=1.5** en 5m. Para redeems, ver [EVITAR_429_RELAYER.md](EVITAR_429_RELAYER.md).

---

## ¿Estamos al máximo de velocidad?

**Sí, en la práctica.** Con `PLACE_45_5M_LOOP_INTERVAL_SECONDS=0.25` (y `PLACE_45_LOOP_INTERVAL_SECONDS=0.25` en 15m):

- **0,25 s** es el mínimo configurado en código (config aplica `max(0.25, ...)`). Bajar a 0,2 o 0,15 aumentaría poco la reactividad y sí el riesgo de acercarse a límites de Gamma/Data si hay muchos mercados o muchas posiciones.
- Las latencias reales vienen de: **Gamma** (get_market_info, cache 20 s), **CLOB** (balance cache 8 s, fee-rate cache 2 min), **WS** (precios en tiempo real). El sleep del bucle no es el cuello de botella.
- **Recomendación:** mantener **0,25 s**. Para “máxima velocidad” ya está; no hace falta bajar más.

---

## Desviación por fee (precio ajustado al taker fee)

En mercados **5m y 15m crypto**, Polymarket aplica **taker fee** (hasta ~1,56% efectivo en 50c; a 45c ≈ 1,53%). Documentación: [Polymarket – Fees](https://docs.polymarket.com/trading/fees).

- Fórmula: `fee = C × feeRate × (p × (1 - p))^exponent` (Fee Rate 0,25, exponent 2 para crypto).
- El coste efectivo por share es **mayor** que el precio de la orden: a 0,45 $/share pagas ~1,53% de fee → coste efectivo ≈ 0,45 × 1,0153 ≈ 0,457.

**Idea “desviación por fee”:** colocar el **limit un poco por debajo** del precio nominal (p. ej. 0,443 en vez de 0,45) para que, **después del fee**, el coste efectivo se acerque al target (0,45). Así mejoras un poco el edge cuando ambas patas llenan, sin subir el riesgo (sigue siendo par 45c lógico).

- **Cálculo aproximado:** si effective_rate ≈ 1,5%, entonces `limit = 0.45 / (1 + 0.015) ≈ 0.443`.
- **En código:** variables de entorno `PLACE_45_5M_FEE_ADJUST_PCT` y `PLACE_45_FEE_ADJUST_PCT` (0–0,05). Precio de orden = `PRICE * (1 - FEE_ADJUST_PCT)`. Por defecto **0** (desactivado). Ejemplo: `PLACE_45_5M_FEE_ADJUST_PCT=0.015` → órdenes a 0,443 en vez de 0,45.
- **Riesgo:** a 0,44–0,443 el libro puede tener menos liquidez; el fill rate podría bajar un poco. Conviene probar en backtest o con poco tamaño antes de subir el ajuste.

Referencia: en mercados de predicción, el coste efectivo suele incluir spread + fee + impacto; ver literatura maker/taker (p. ej. [Fees, Rebates, and Maker/Taker Math](https://axon.trade/fees-rebates-and-maker-taker-math)).

---

## Correr los dos bots a la vez (15m + 5m)

**¿Afecta, relentiza o bloquea la API?** En la práctica **no**. Los límites son por servicio y el uso conjunto sigue muy por debajo.

| Recurso      | Límite        | Uso estimado con 15m + 5m                     |
|-------------|---------------|------------------------------------------------|
| **Gamma**   | 500 req/10 s  | Pocas req: solo al comprobar próximo mercado (slug). Muy por debajo. |
| **CLOB**    | 9.000/10 s    | Órdenes, libro, balance (cache 8 s). Despreciable. |
| **Data API**| 1.000/10 s    | /positions cada ciclo en cada bot. ~50–80/10 s. Muy por debajo. |
| **Relayer** | **25 req/min**| **Compartido entre ambos bots.** Aquí sí puede haber límite. |
| **WS**      | 1 conexión/bot | Cada bot su propia conexión (15m y 5m distintos). Sin problema. |

**Conclusión**

- **No bloquea ni relentiza** Gamma, CLOB ni Data API: el uso combinado sigue holgadamente dentro de los límites.
- **Único punto a vigilar: relayer.** Los dos bots comparten el mismo límite de **25 redeems/minuto**. Si ambos redimen mucho a la vez, puedes acercarte al límite o recibir 429.

**Recomendaciones al correr 15m y 5m juntos**

1. **Delay entre redeems**  
   Usar `RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS=3` (o `PLACE_45_5M_RELAYER_DELAY` / `PLACE_45_RELAYER_DELAY` según corresponda) para no disparar muchos redeems seguidos.

2. **Repartir en el tiempo**  
   Si quieres, pon un `REDEEM_INTERVAL` distinto en cada bot (ej. 15m cada 60 s, 5m cada 45 s) para que no coincidan siempre.

3. **Si sale 429**  
   El código ya puede pasar a redeem on-chain tras 429; aun así, subir un poco el delay (p. ej. 4–5 s) suele evitar llegar al límite.

En resumen: puedes tener **los dos bots a la vez** sin que la API se bloquee o se relentice; solo conviene no saturar el **relayer** (delay entre redeems y, si hace falta, intervalos de redeem un poco separados).

---

## Resumen: qué poner para “máxima velocidad”

**place_45**

- `PLACE_45_LOOP_INTERVAL_SECONDS=0.25`
- `PLACE_45_REDEEM_INTERVAL_SECONDS=0` (redeem cada ciclo)
- `RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS=0` (asumiendo no superar 25/min)

**copy_trader**

- `COPY_TRADER_FETCH_INTERVAL=0.3`
- Opcional: bajar `COPY_TRADER_REDEEM_INTERVAL_SECONDS` (mínimo 30)

**place_45_5m**

- Hoy el bucle es fijo 3 s; para igualar a place_45 haría falta añadir algo como `LOOP_INTERVAL_SECONDS` (p. ej. env) y usarlo en el `sleep` del bucle.

**Cambios ya aplicados en código**

- **place_45:** `REDEEM_STATUS_POLL_INTERVAL` (default 2 s), `GAMMA_HTTP_TIMEOUT` (default 10 s).
- **copy_trader:** `REDEEM_STATUS_POLL_INTERVAL` (default 2 s), `DATA_API_HTTP_TIMEOUT` (default 10 s).
- **place_45_5m:** `LOOP_INTERVAL_SECONDS` (default 3, min 0.25), `REDEEM_STATUS_POLL_INTERVAL`, `GAMMA_HTTP_TIMEOUT`.
- **ws_book_feed:** `IDLE_TIMEOUT_S = 30` (detectar libro obsoleto antes).

---

## Variables de entorno para máxima velocidad (resumen)

```bash
# place_45
PLACE_45_LOOP_INTERVAL_SECONDS=0.25
PLACE_45_REDEEM_INTERVAL_SECONDS=0
PLACE_45_REDEEM_STATUS_POLL_INTERVAL=2
PLACE_45_GAMMA_HTTP_TIMEOUT=10
RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS=0

# place_45_5m
PLACE_45_5M_LOOP_INTERVAL_SECONDS=0.25
PLACE_45_5M_REDEEM_STATUS_POLL_INTERVAL=2
PLACE_45_5M_GAMMA_HTTP_TIMEOUT=10

# copy_trader
COPY_TRADER_FETCH_INTERVAL=0.3
COPY_TRADER_REDEEM_STATUS_POLL_INTERVAL=2
COPY_TRADER_DATA_API_HTTP_TIMEOUT=10

# Desviación por fee (opcional): limit price = 0.45 * (1 - FEE_ADJUST_PCT). 0 = desactivado.
# PLACE_45_5M_FEE_ADJUST_PCT=0.015
# PLACE_45_FEE_ADJUST_PCT=0.015
```
