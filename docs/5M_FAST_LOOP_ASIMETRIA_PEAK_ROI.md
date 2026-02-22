# 5m: Fast loop, asimetría de apuestas y captura de pico de ROI

Respuestas a: (1) qué beneficio podemos sacar del fast loop para el bot 5m, (2) por qué a veces no se apuesta “igual 0.45 0.45” y cómo verlo en logs, (3) si podemos implementar captura de pico de ROI y cómo cuadra con el bot.

---

## 1. Beneficio del fast loop para el bot 5m

**Qué es el fast loop (resumen):** Usar el precio de un CEX (ej. Binance) que se actualiza antes que Polymarket; entrar en la ventana de ~5–15 ms antes de que el book de Polymarket reaccione.

**Qué tenemos hoy en 5m:**
- Entrada fija a 0.45 en UP y DOWN (par neutral).
- Bail cuando un lado supera umbral (BAIL_PRICE, BAIL_BTC_PCT, etc.).
- No usamos señal externa de “momentum” para decidir cuánto apostar a cada lado.

**Beneficios posibles (sin tener que replicar su infra de latencia):**

| Idea | Descripción | Esfuerzo |
|------|-------------|----------|
| **Filtro por momentum CEX** | Si el precio BTC (Binance/RTDS) se mueve >X% en el último minuto, no entrar (evitar entrar en picos de volatilidad) o retrasar la entrada. | Bajo: ya tenemos `btc_feed`; añadir umbral y skip. |
| **Señal de confirmación** | Solo entrar si el movimiento reciente del CEX “cuadra” con que el mercado aún está cerca de 50/50 (evitar entrar cuando el mercado ya se fue). | Medio: definir “cuadra” y usar WS + CEX. |
| **Sesgo opcional UP/DOWN** | Si CEX sube fuerte en la ventana previa, apostar un poco más a UP que a DOWN (o al revés). Implica salir del 50/50 estricto (PCT_UP/PCT_DOWN). | Medio: nuevos parámetros y backtest. |

**Recomendación:** Empezar por un **filtro de volatilidad**: si `btc_feed` indica un movimiento >X% en 1–2 min, no abrir ese mercado (o esperar al siguiente). Eso no requiere latencia extrema y puede reducir entradas en momentos muy movidos. La “captura de ventana de 5 ms” tipo OpenClaw requiere infra propia de baja latencia; no la tenemos ni es prioritaria.

---

## 2. Asimetría 0.45 / 0.45 — qué apostamos y cómo verlo en logs

**Intención del bot:** Siempre apostamos **el mismo número de shares** a UP y a DOWN, al mismo precio **0.45**. Es decir: UP N @ 0.45 y DOWN N @ 0.45, con el **mismo N**.

**Por qué a veces parece “menos a un lado”:**

1. **N cambia entre mercados (no entre UP y DOWN)**  
   N sale de Kelly: `budget × 50% / 0.45`, con `budget` recalculado según balance. Si el balance baja, N baja (ej. 6→5). Si sube, N puede subir (ej. 6→10). En un **mismo** mercado siempre colocamos UP N y DOWN N con el **mismo N**; lo que varía es N de un mercado a otro.

2. **Posiciones con UP ≠ DOWN (fills)**  
   Aunque coloquemos 6 UP y 6 DOWN, puede llenarse solo una pata (single leg) o llenarse 6 en un lado y 4 en el otro. Entonces en la **posición** verás por ejemplo UP 6 DN 4. Eso es asimetría de **ejecución**, no de intención. En logs verás `[FILL] SINGLE LEG` o `[FILL] PAR COMPLETO` y en la línea de ciclo `UP X DN Y`.

**Dónde verlo en logs:**

- Al arrancar: línea tipo  
  `Shares UP/DN : 6 + 6 @ $0.45`  
  y `SDK ready [5m]. ... UP: 6 DN: 6 @ 0.45`.
- Al colocar: dos líneas consecutivas  
  `[BUY] UP  6 @ 0.45 ... cost=$2.70`  
  `[BUY] DOWN 6 @ 0.45 ... cost=$2.70`  
  (mismo número de shares y mismo coste por lado).
- En la línea de ciclo (cada ciclo):  
  `↳ UP X DN Y Sh(Σ)=Z`  
  Si X≠Y es por fills (uno llenó más que el otro o single leg).

**Resumen:** El bot **ordena** siempre lo mismo a cada lado (50/50 en shares). Si ves “menos a un lado” en **órdenes**, busca en el mismo mercado las dos líneas `[BUY] UP` y `[BUY] DOWN`: deberían tener el mismo número. Si ves “menos a un lado” en **posiciones** (UP X DN Y con X≠Y), es por cómo se llenaron las órdenes, no porque hayamos pedido menos a un lado.

---

## 3. Captura de pico de ROI (take profit en el pico)

**Idea:** Cuando el “profit total” (valor de posiciones + CLOB respecto al coste o al inicio de sesión) **sube** y luego **baja** desde ese pico, “capturar” vendiendo (bail) para asegurar parte del beneficio en lugar de esperar solo al redeem.

**Cómo encaja con el bot actual:**
- **Bail:** Ya vendemos un lado cuando el precio nos perjudica (cortar pérdidas).
- **Redeem:** Al cierre del mercado cobramos el lado ganador.
- **Peak ROI:** Sería “vender cuando vamos en beneficio pero el beneficio deja de subir” (cerrar en el pico relativo).

**Métricas que ya tenemos:**
- Por mercado: `value` (valor actual de la posición) e `inv = (up_shares + dn_shares) * 0.45` (coste). Beneficio no realizado por mercado = `value - inv`.
- Sesión: `_total_now = CLOB + sum(value)` y `_session_start_bal`. G/P sesión = `_total_now - _session_start_bal`.
- En la línea de ciclo ya mostramos ▲/▼ cuando `value >= inv` por mercado.

**Diseño posible para “captura de pico”:**

1. **Tracking:** En cada ciclo, profit actual de sesión = `total_now - session_start_bal`. Guardar `peak_session_profit = max(peak_session_profit, profit_actual)`.
2. **Condición de disparo:** Cuando `profit_actual < peak_session_profit - umbral` (ej. bajada de $5 o 5% desde el pico), activar “take profit”.
3. **Acción:** Para mercados donde estamos en beneficio (`value > inv`), ejecutar **bail** (vender al bid) en uno o ambos lados para fijar beneficio, en lugar de esperar al redeem.

**Consideraciones:**
- **Slippage:** Vender (bail) tiene coste (bid < ask, fees). Solo compensa si la caída desde el pico es mayor que ese coste.
- **Umbral:** Tiene que ser configurable (ej. `PLACE_45_5M_PEAK_CAPTURE_DROP_USD` o `_PCT`) para no disparar en cada pequeña oscilación.
- **Por mercado vs global:** Se puede hacer “cuando el profit de **sesión** cae X desde su pico” (global) o “cuando el profit de **este mercado** cae X desde su pico” (por mercado). Global es más simple y coherente con “profit total del mercado” que comentas.

**Conclusión:** Sí se puede implementar y cuadra con el bot: sería una capa encima del bail actual (“bail por beneficio” cuando el ROI total de sesión cae desde un pico). Requiere:
- Variables de config (umbral en $ o %).
- Guardar `peak_session_profit` y comparar cada ciclo.
- Opción para activar/desactivar (ej. `PLACE_45_5M_PEAK_CAPTURE_ENABLED`).

**¿Con nuestra velocidad perdemos picos grandes?**  
Con ciclos de varios segundos no estamos capturando ventanas de 5 ms; estamos mirando el profit de sesión cada ciclo. El riesgo es: si el profit **sube mucho y cae muy rápido** dentro de un solo ciclo (p. ej. en 2–3 s), podemos ver ya la caída y vender “después del pico”. Para no perder picos grandes: (1) umbral de caída no demasiado pequeño (ej. 5% del pico o $X, no 1%), y (2) opcionalmente reducir un poco el intervalo del ciclo cuando hay posiciones abiertas. Aun así, la captura de pico sigue siendo “con nuestra velocidad”: fijamos ganancia cuando vemos que el beneficio **ya bajó** desde un máximo reciente; no intentamos vender en el tick exacto del máximo. Si quieres implementarla más adelante, el siguiente paso es definir umbrales por defecto y dónde en el loop insertar la lógica (tras actualizar `_cycle_line_pos_cache` y calcular `_total_now`).

---

## 4. Filtro de volatilidad (implementado)

- **Config:** `PLACE_45_5M_VOLATILITY_FILTER_PCT` (0 = desactivado). Si BTC se mueve más de este % en `PLACE_45_5M_VOLATILITY_WINDOW_SECONDS` (por defecto 120 s), no se entra en ese mercado.
- **Dónde:** En `place_45_5m.py`, justo después del encabezado del mercado y antes del depth check. Usa `btc_feed.pct_move_over_last_seconds()` (historial Binance en `ws_btc_price_feed`).
- **Activar:** En `.env`, por ejemplo `PLACE_45_5M_VOLATILITY_FILTER_PCT=0.5` (no entrar si BTC movió ±0.5% en 2 min).
