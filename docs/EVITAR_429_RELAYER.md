# Cómo evitar 429 (rate limit) del relayer

El **relayer** de Polymarket (redeems gasless) tiene límites estrictos. Si los superas, recibes **HTTP 429** o "Not possible yet, will retry". Esto **no es un fallo del código**: es throttling del servicio. Aquí cómo evitarlo.

---

## Límites oficiales (documentación Polymarket)

| Límite | Valor | Fuente |
|--------|--------|--------|
| **Relayer `/submit`** | **25 peticiones / 1 minuto** | [Rate Limits](https://docs.polymarket.com/quickstart/introduction/rate-limits) |
| **Transacciones por día (Unverified)** | **100 / día** | [Builder Tiers](https://docs.polymarket.com/developers/builders/builder-tiers) |
| **Transacciones por día (Verified)** | 3.000 / día | Builder Tiers |
| **Transacciones por día (Partner)** | Ilimitado | Builder Tiers |

Cada **redeem** = 1 petición al relayer = 1 transacción. Las que fallan también cuentan para el cupo.

---

## ¿Me bloquean para siempre? ¿Puedo dejar los bots encendidos?

**No es un bloqueo permanente.** Según la [documentación de Polymarket](https://docs.polymarket.com/quickstart/introduction/rate-limits):

- Los límites usan **ventanas de tiempo deslizantes** (p. ej. por minuto, por día). No hay “baneo”: cuando se te pasa el límite, las peticiones se **rechazan con 429** en ese momento; al pasar el tiempo, la ventana se mueve y vuelves a tener cupo.
- Las peticiones que se pasan del límite se **retrasan o encolan** (throttling), no suelen borrarte la cuenta. Si ves 429 de forma seguida es porque sigues por encima del límite en esa ventana.

**En la práctica:**

| Límite | Cuándo “se desbloquea” |
|--------|-------------------------|
| **25/min (relayer)** | En **~1 minuto** la ventana deslizante ya no incluye las peticiones antiguas; los siguientes redeems pueden pasar (si no vuelves a llenar el minuto). |
| **100 tx/día (Unverified)** | Al **cambiar el día** (cupo diario nuevo). No está documentado si es medianoche UTC o 24 h rodantes; en cualquier caso, al día siguiente tienes cupo de nuevo. |

**¿Sigo pidiendo y me quedo bloqueado?** No. Seguir enviando peticiones no te bloquea más tiempo. Lo que pasa es que **mientras** estés por encima del límite, esas peticiones recibirán 429. En cuanto baje el uso en la ventana (pasa 1 min o el nuevo día), las siguientes peticiones pueden aceptarse. No hay castigo extra por tener los bots encendidos.

**Recomendación:** Puedes **dejar los bots encendidos**. El código ya trata el 429 como “reintentar luego” (siguiente ciclo). Cuando el relayer vuelva a aceptar (al pasar el minuto o al resetear el día), los redeems se ejecutarán solos. Con la configuración recomendada (intervalos altos, pocos redeems por pasada, delay entre redeems) reduces que vuelva a pasarte.

---

## Qué hacer para no pasarte

### 1. Respetar 25 redeems por minuto

- No envíes más de **25 redeems en el mismo minuto**.
- En el código: **limita cuántos redeems haces por “pasada”** (`MAX_REDEEMS_PER_RUN`) y **espacia las pasadas** (`REDEEM_INTERVAL`).
- Opcional: activar **delay entre redeems** en la misma pasada (`RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS`) para no concentrar muchos en pocos segundos.

### 2. Respetar el cupo diario (100 tx si eres Unverified)

- **100 tx/día** ≈ 4 tx/hora de media si el bot corre 24 h.
- Configuración recomendada:
  - **Copy_trader:** `REDEEM_INTERVAL` alto (600–900 s), `MAX_REDEEMS_PER_RUN=5` (o menos).
  - **place_45 / place_45_5m:** opcional `MAX_REDEEMS_PER_RUN=5` para evitar picos.

### 3. Variables de entorno por bot

| Variable | Bot | Recomendado | Descripción |
|----------|-----|-------------|-------------|
| `COPY_TRADER_REDEEM_INTERVAL_SECONDS` | copy_trader | **600–900** | Segundos entre pasadas de redeem. 900 = 15 min → ~4 pasadas/hora. |
| `COPY_TRADER_MAX_REDEEMS_PER_RUN` | copy_trader | **5** | Máx. redeems por pasada. 0 = sin límite (riesgo de 429). |
| `RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS` | todos | **3** | Segundos de espera entre cada redeem dentro de una pasada. 3 s → máx. 20/min, por debajo de 25/min. |
| `PLACE_45_REDEEM_INTERVAL_SECONDS` | place_45 | 60–120 | Segundos entre pasadas. |
| `PLACE_45_MAX_REDEEMS_PER_RUN` | place_45 | **5** (opcional) | Máx. por pasada. 0 = sin límite. |
| `PLACE_45_5M_MAX_REDEEMS_PER_RUN` | place_45_5m | **5** (opcional) | Igual para place_45_5m. |

---

## Ejemplo .env para evitar 429 (Unverified, ~100 tx/día)

```env
# --- Relayer: evitar 429 (25/min, 100/día Unverified) ---
# Delay entre cada redeem en la misma pasada (recomendado 3 s)
RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS=3

# --- copy_trader ---
COPY_TRADER_REDEEM_INTERVAL_SECONDS=900
COPY_TRADER_MAX_REDEEMS_PER_RUN=5

# --- place_45 / place_45_5m (opcional) ---
PLACE_45_REDEEM_INTERVAL_SECONDS=120
PLACE_45_MAX_REDEEMS_PER_RUN=5
PLACE_45_5M_MAX_REDEEMS_PER_RUN=5
```

Con esto:
- Cada pasada de redeem envía como mucho 5 tx y, con delay 3 s, en ~15 s → bien por debajo de 25/min.
- Con redeem cada 900 s en copy_trader, tienes margen para no gastar las 100 tx/día en pocas horas.

---

## Si ya ves 429

1. **Sube** `REDEEM_INTERVAL` (menos pasadas por hora).
2. **Baja** `MAX_REDEEMS_PER_RUN` (menos tx por pasada).
3. **Pon** `RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS=3` (o 2.5) para no concentrar redeems.
4. Usa "Redeem all" (Telegram o tecla `r`) solo cuando haga falta, en lugar de dejar que los bots rediman muy seguido.
5. Si necesitas más de 100 tx/día: solicitar tier **Verified** (3.000/día) en [Builder Tiers](https://docs.polymarket.com/developers/builders/builder-tiers) (contacto: builder@polymarket.com).

---

## Resumen

| Objetivo | Acción |
|----------|--------|
| No superar 25/min | `MAX_REDEEMS_PER_RUN` ≤ 5–10 y/o `RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS=3` |
| No superar 100/día | `REDEEM_INTERVAL` alto (600–900 s en copy_trader), límite por pasada 5 |
| Si aun así 429 | Subir intervalos, bajar máximos por pasada; el código reintentará en la siguiente pasada |

El código ya trata 429 como "reintentar luego"; con esta configuración reduces cuándo ocurre.
