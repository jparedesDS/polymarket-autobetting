# Copy_trader: opciones por parámetro

Cada variable se puede ajustar según riesgo, presupuesto y límite de tx/día. Abajo: **qué hace** y **varias opciones** para elegir.

---

## 1. COPY_TRADER_USER_ADDRESSES

**Qué es:** Direcciones (wallets) del trader o traders que quieres copiar.  
**Formato:** Una o varias, separadas por coma.

| Opción | Valor ejemplo | Cuándo usarlo |
|--------|----------------|----------------|
| Un solo trader | `0x1234...abcd` | Menos ruido, más fácil de seguir, menos carga API. |
| 2–3 traders | `0xaaa...,0xbbb...,0xccc...` | Diversificar sin pasarte. |
| Muchos traders | 4+ direcciones | Más señales y más riesgo de sobreexposición; sube FETCH_INTERVAL o MAX_BUYS_PER_MARKET. |

---

## 2. COPY_TRADER_PROXY_WALLET

**Qué es:** Wallet donde se ven tus posiciones y balance (la que opera si usas proxy).

| Opción | Valor | Cuándo usarlo |
|--------|--------|----------------|
| Misma que la clave | *(dejar vacío)* | Usas solo la EOA de POLYMARKET_PRIVATE_KEY. |
| Otra wallet (proxy) | `0x...` | Si operas con Gnosis Safe u otra wallet; pon aquí esa dirección. |

---

## 3. COPY_TRADER_COPY_SIZE_USD

**Qué es:** Base en USD por operación. El tamaño real es `min(COPY_SIZE_USD * PCT/100, MAX_USD_PER_MARKET)`.

| Opción | Valor | Riesgo / uso |
|--------|--------|----------------|
| Bajo | `5` – `10` | Pruebas o cuentas pequeñas. |
| Medio | `15` – `25` | Uso normal, default 15. |
| Alto | `30` – `50` | Cuenta grande y aceptas más riesgo por trade. |

---

## 4. COPY_TRADER_PCT

**Qué es:** Porcentaje (1–100) aplicado a COPY_SIZE_USD. Ej.: SIZE=15, PCT=65 → 9.75 USD por trade (con tope MAX_USD_PER_MARKET).

| Opción | Valor | Efecto |
|--------|--------|--------|
| Conservador | `40` – `50` | Menos $ por trade. |
| Equilibrado | `65` (default) | Medio. |
| Agresivo | `80` – `100` | Casi todo el COPY_SIZE_USD hasta el tope por mercado. |

---

## 5. COPY_TRADER_MAX_USD_PER_MARKET

**Qué es:** Máximo USD que puedes tener “en juego” por mercado (suma de compras en ese mercado).

| Opción | Valor | Cuándo usarlo |
|--------|--------|----------------|
| Bajo | `15` – `25` | No quieres mucha exposición en un solo mercado. |
| Medio | `30` – `40` (default 40) | Balance exposición/riesgo. |
| Alto | `50` – `100` | Aceptas más concentración por mercado. |

---

## 6. COPY_TRADER_FETCH_INTERVAL

**Qué es:** Segundos entre cada consulta a la API de actividad del trader (polling).

| Opción | Valor | Latencia vs carga |
|--------|--------|---------------------|
| Muy rápido | `0.3` – `0.5` | Menor retraso; más requests. |
| Normal | `0.5` – `1.0` | Buen equilibrio (default 0.5). |
| Suave | `1.0` – `2.0` | Menos carga API; copias con algo más de retraso. |

---

## 7. COPY_TRADER_REDEEM_INTERVAL_SECONDS

**Qué es:** Cada cuántos segundos se hace una pasada de redeem (gasless). Con límite ~100 tx/día, conviene no bajar mucho.

| Opción | Valor | Uso |
|--------|--------|-----|
| Frecuente | `90` – `180` | Si no te preocupa el límite de tx. |
| Con límite 100 tx/día | `600` (10 min) – `900` (15 min) | Recomendado para no pasarte. |
| Muy espaciado | `1200` – `1800` | Redeems pocas veces al día. |

---

## 8. COPY_TRADER_MAX_REDEEMS_PER_RUN

**Qué es:** Máximo de redeems por pasada (cada pasada = 1 tx por mercado redimido).

| Opción | Valor | Uso |
|--------|--------|-----|
| Sin límite | `0` | Si no tienes tope de tx. |
| Con 100 tx/día | `5` (default) | Reparte redeems en el día. |
| Muy conservador | `2` – `3` | Aún menos tx de redeem. |

---

## 9. COPY_TRADER_ACTIVITY_LIMIT

**Qué es:** Número de trades que se piden por request a la API de actividad.

| Opción | Valor | Cuándo |
|--------|--------|--------|
| Bajo | `50` – `100` | Trader con pocos trades. |
| Normal | `200` (default) | Uso general. |
| Alto | `300` – `500` | Trader muy activo. |

---

## 10. COPY_TRADER_PREVIEW_MODE

**Qué es:** Si está activo, no se envían órdenes ni redeems; solo se registra lo que se haría.

| Opción | Valor | Uso |
|--------|--------|-----|
| Producción | `false` | Operar de verdad. |
| Prueba | `true` | Ver lógica sin gastar ni redimir. |

---

## 11. COPY_TRADER_MAX_BUYS_PER_MARKET

**Qué es:** Máximo de compras (BUY) por mercado/asset. Evita acumular demasiado en un solo mercado.

| Opción | Valor | Efecto |
|--------|--------|--------|
| Una sola entrada | `1` | Solo la primera compra del trader en ese mercado. |
| Un par de entradas | `2` (default) | Algo de promedio. |
| Sin límite | `0` | Todas las compras que haga el trader (más exposición). |

---

## 12. COPY_TRADER_SKIP_BTC_15M

**Qué es:** Si está activo, no se copian ni redimen mercados BTC 15m (los gestiona place_45).

| Opción | Valor | Cuándo |
|--------|--------|--------|
| place_45 activo | `true` (default) | Evitar solapamiento con place_45. |
| Sin place_45 | `false` | Copy_trader también copia/redime BTC 15m. |

---

## Presets de ejemplo

**Conservador (poco riesgo, respetar ~100 tx/día):**
```env
COPY_TRADER_COPY_SIZE_USD=10
COPY_TRADER_PCT=50
COPY_TRADER_MAX_USD_PER_MARKET=25
COPY_TRADER_FETCH_INTERVAL=1.0
COPY_TRADER_REDEEM_INTERVAL_SECONDS=600
COPY_TRADER_MAX_REDEEMS_PER_RUN=5
COPY_TRADER_MAX_BUYS_PER_MARKET=2
COPY_TRADER_SKIP_BTC_15M=true
```

**Equilibrado (defaults ajustados para 100 tx/día):**
```env
COPY_TRADER_COPY_SIZE_USD=15
COPY_TRADER_PCT=65
COPY_TRADER_MAX_USD_PER_MARKET=40
COPY_TRADER_FETCH_INTERVAL=0.5
COPY_TRADER_REDEEM_INTERVAL_SECONDS=600
COPY_TRADER_MAX_REDEEMS_PER_RUN=5
COPY_TRADER_MAX_BUYS_PER_MARKET=2
COPY_TRADER_SKIP_BTC_15M=true
```

**Agresivo (más tamaño y frecuencia; asume más tx o límite mayor):**
```env
COPY_TRADER_COPY_SIZE_USD=25
COPY_TRADER_PCT=80
COPY_TRADER_MAX_USD_PER_MARKET=60
COPY_TRADER_FETCH_INTERVAL=0.5
COPY_TRADER_REDEEM_INTERVAL_SECONDS=180
COPY_TRADER_MAX_REDEEMS_PER_RUN=0
COPY_TRADER_MAX_BUYS_PER_MARKET=3
COPY_TRADER_SKIP_BTC_15M=true
```

Puedes mezclar opciones de distintos presets (por ejemplo, tamaño conservador con redeem equilibrado para 100 tx/día).
