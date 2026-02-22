# Revisión .env y afinado bot 5m (sin claves)

Resumen de lo que tienes configurado para el bot 5m y cómo afinar según el comportamiento en vivo.

---

## 1. Tu .env actual (solo variables; sin claves/tokens)

### Que están bien (no tocar a menos que cambie algo)
- **POLYMARKET_PRIVATE_KEY** = (definida)
- **POLYMARKET_API_KEY / SECRET / PASSPHRASE** = vacíos → se derivan de la clave ✓
- **POLYMARKET_BUILDER_*** = (definidos para relayer gasless)
- **RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS** = 3 ✓
- **TELEGRAM_BOT_TOKEN** y **TELEGRAM_ALLOWED_CHAT_IDS** = (definidos)

### 5m — Velocidad (lo que cambiamos para menos single-leg y menos 429)
| Variable | Valor actual | Rol |
|----------|-------------|-----|
| PLACE_45_5M_LOOP_INTERVAL_SECONDS | 3 | Ciclo del bucle (cada 3 s) |
| PLACE_45_5M_REDEEM_INTERVAL_SECONDS | 60 | Pasada de redeem cada 60 s |
| PLACE_45_5M_ORDER_SIDES_DELAY_SECONDS | 1.5 | Delay entre colocar UP y luego DOWN (secuencial) |
| PLACE_45_5M_MAX_REDEEMS_PER_RUN | 5 | Máx redeems por pasada |
| PLACE_45_5M_REDEEM_STATUS_POLL_INTERVAL | 1 | Poll estado de la tx redeem (s) |
| PLACE_45_5M_GAMMA_HTTP_TIMEOUT | 5 | Timeout Gamma API (s) |

### 5m — Tamaño y riesgo (modo recuperación / conservador)
| Variable | Valor actual | Rol |
|----------|-------------|-----|
| PLACE_45_5M_KELLY_FRACTION | 0.06 | 6% del bankroll por mercado |
| PLACE_45_5M_MAX_MARKETS | 2 | Máx 2 mercados a la vez (12% exposición) |
| PLACE_45_5M_P_BOTH_FILL_MODEL | 0.70 | Fill rate modelo (conservador) |
| PLACE_45_5M_BAIL_PRICE | 0.68 | Vender perdedor si el otro lado ≥ 0.68 |
| PLACE_45_5M_BAIL_BTC_PCT | 0.5 | Bail por movimiento BTC 0.5% |
| PLACE_45_5M_ENTER_SECS_AFTER_OPEN_MAX | 180 | No entrar si pasaron >180 s desde apertura |
| PLACE_45_5M_SESSION_STOP_LOSS_PCT | 0 | Stop-loss sesión desactivado |

### Redeem / relayer
| Variable | Valor actual | Rol |
|----------|-------------|-----|
| RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS | 3 | Delay entre cada redeem en una pasada |
| PLACE_45_5M_REDEEM_FAILURES_BEFORE_ONCHAIN | 1 | Tras 1 fallo relayer → pasar a on-chain |
| PLACE_45_5M_REDEEM_ONCHAIN_COOLDOWN_SECONDS | 43200 | 12 h antes de volver a probar relayer |
| PLACE_45_5M_HOURLY_ONCHAIN_SWEEP | true | Barrido on-chain cada hora |

---

## 2. Qué vigilar en vivo (logs / Telegram / dashboard)

1. **Fill real** (en el resumen cada ~80 ciclos o en Telegram)
   - "Entrados / Ambos / Single / Bail" → **Fill real: X%**
   - Objetivo: que **Fill real** se acerque o supere el modelo (70%). Si hay muchos Single → subir un poco ORDER_SIDES_DELAY o bajar velocidad.

2. **Single LEG** en el log
   - Si ves muchas líneas `[FILL] SINGLE LEG — solo UP llenó` (o solo DN) → más riesgo de pérdida. Afinar: ORDER_SIDES_DELAY_SECONDS (subir a 2) o no bajar LOOP por debajo de 3.

3. **429 o errores de redeem**
   - Si aparece 429 o "Not possible yet" en redeem → el relayer está al límite. Subir REDEEM_INTERVAL (ej. 90) o asegurar RELAYER_DELAY=3 y MAX_REDEEMS_PER_RUN=5. Con FAILURES_BEFORE_ONCHAIN=1 ya pasas a on-chain al primer fallo.

4. **Órdenes: X ok Y err**
   - Si Y (errores) crece mucho → posible rate limit CLOB. Mantener LOOP_INTERVAL ≥ 3 y no poner ORDER_SIDES_DELAY a 0.

5. **Session PnL / ganancia estimada**
   - En Telegram y en log: si tras varias horas el PnL va bien y el fill real se mantiene >65–70%, puedes valorar subir un poco Kelly (ej. 0.07) o MAX_MARKETS (3) más adelante; no el primer día.

---

## 3. Cómo afinar los números

### Delay entre UP y DOWN (ORDER_SIDES_DELAY_SECONDS)
- **Ahora:** 1.5 s (secuencial).
- **Muchos Single LEG:** probar 2 o 2.5.
- **Fill muy bueno y quieres más velocidad:** bajar a 1.0 (no a 0 salvo que sepas lo que haces).

### Loop (LOOP_INTERVAL_SECONDS)
- **Ahora:** 3 s.
- **Estable y sin 429:** puedes bajar a 2 si quieres un poco más de reactividad.
- **Si ves errores de API o 429:** subir a 4 o 5.

### Redeem (REDEEM_INTERVAL_SECONDS)
- **Ahora:** 60 s.
- **Si el relayer da 429:** subir a 90 o 120.
- **Si todo va bien y quieres recuperar USDC un poco antes:** bajar a 45 (no por debajo de 30 con 100 tx/día).

### Resumen de cambios típicos
| Situación | Ajuste sugerido |
|-----------|------------------|
| Muchos Single LEG | ORDER_SIDES_DELAY_SECONDS=2 (o 2.5) |
| 429 en redeem | REDEEM_INTERVAL_SECONDS=90, RELAYER_DELAY=3 |
| Demasiado lento / quieres más reacción | LOOP_INTERVAL_SECONDS=2, ORDER_SIDES_DELAY=1 |
| Fill real >75% varias horas | Valorar KELLY_FRACTION=0.07 o MAX_MARKETS=3 más adelante |

---

## 4. Orden de lectura en .env (por si hay duplicados)

En tu .env, **la última línea que define una variable gana**. Tienes:
- `PLACE_45_5M_P_BOTH_FILL_MODEL=0.76` más arriba y luego `0.70` en "Modo recuperación" → **vale 0.70**.
- Kelly y MAX_MARKETS también quedan en 0.06 y 2 por la sección de recuperación.

Está coherente: modo conservador (6%, 2 mercados, fill modelo 70%).
