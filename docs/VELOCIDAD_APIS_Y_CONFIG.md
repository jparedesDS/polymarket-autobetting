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

## Límites de Polymarket (no superar)

- **Gamma:** 500 req/10 s events, 300 markets.  
- **CLOB:** 9.000 req/10 s general; /book 1.500/10 s.  
- **Data API:** 1.000 req/10 s; /positions 150/10 s, /trades 200/10 s.  
- **Relayer:** 25 req/min; si superas, 429.  
- **WS:** PING cada 10 s (mínimo documentado).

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
```
