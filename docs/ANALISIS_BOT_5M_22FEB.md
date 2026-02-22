# Análisis bot 5m (22 feb) — bugs y optimizaciones

Revisión de logs y estado del bot 5m en ejecución para detectar bugs y mal funcionamiento.

---

## Fuentes analizadas

- **session_5m.json**: estado actual (balance, órdenes, redeems, errors).
- **logs/bot_5m_20260222.log**: últimas ~350 líneas y búsqueda de WARNING/ERROR/patrones críticos.
- **Redeem, Fill, Bail, SESSION SUMMARY**: comportamiento en sesiones anteriores del mismo día.

---

## Hallazgos (sin bugs críticos)

1. **Lógica de negocio**
   - Órdenes colocadas (2 ok, 0 err en sesión actual), market_resolved → redeem inmediato, bail-out ejecutado cuando toca (UP ask ≥ 0.68), redeems on-chain cuando relayer 429. Todo coherente.

2. **Redeem**
   - "skip ... API closed=False" es esperado (Gamma puede ir retrasado); el bot reintenta en el siguiente ciclo. "24 mercados en past_markets, 2 por reclamar" con skip por closed=False es correcto.

3. **SESSION SUMMARY**
   - Ciclo ~cada 20 iteraciones, Kelly recalculado, next redeem en 59s. Sin anomalías.

4. **session_5m.json**
   - `errors: []`, redemptions/orders coherentes. Escritura con throttle 12s y atómica (tmp + replace) ya implementada.

---

## Problemas corregidos (inflado de logs)

### 1. WS "unknown event: last_trade_price"

- **Qué pasaba:** El CLOB de Polymarket envía el evento `last_trade_price` muy a menudo. El código lo trataba como "unknown" y hacía `logger.debug("WS unknown event: last_trade_price")` en cada mensaje, llenando el log.
- **Cambio:** En `src/bot/ws_book_feed.py` se trata `event_type == "last_trade_price"` como ignorado (sin log). No lo usamos para nada; solo evitamos ruido.

### 2. "Pre-subscribed WS for X (opens in Ns)" cada ciclo

- **Qué pasaba:** Para cada mercado futuro (secs_until > 120) se logueaba cada ciclo (~cada 3s), repitiendo la misma línea con N bajando (318, 315, 312...).
- **Cambio:** Throttle de 60 s por slug: solo se loguea una vez por minuto por mercado. Variable global `_pre_subscribe_log_ts: dict[str, float]` en `place_45_5m.py`.

---

## Resumen

- **No se detectaron bugs de lógica** (redeem, órdenes, bail, exposición, session write).
- **Sí había mal comportamiento de logging:** miles de líneas de "WS unknown event: last_trade_price" y "Pre-subscribed WS for ... (opens in Ns)" por sesión, lo que infla el log y puede afectar I/O.
- **Correcciones aplicadas:** ignorar `last_trade_price` en el WS; throttle 1/min para "Pre-subscribed WS".

Tras reiniciar el bot 5m, los logs deberían crecer mucho menos y seguir mostrando la misma información útil (SESSION SUMMARY, Done, Redeem, Bail, etc.).
