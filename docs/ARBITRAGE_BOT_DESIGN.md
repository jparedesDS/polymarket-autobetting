# Diseño del bot de arbitraje

**Restricción:** No modificar `place_45_5m.py` ni `telegram_bot.py`. Código nuevo en `scripts/bots/arb_bot.py` y config con prefijo `ARB_`.

---

## Objetivo

Capturar **arbitraje intra-market** en Polymarket: cuando en un mercado binario **YES + NO ≠ 1** (tras fees), comprar el par (o el lado infravalorado) con órdenes limit.

---

## Fase 1 — Monitor (solo detección + log)

1. **Entrada:** Lista de mercados activos (Gamma API: `/events` o `/markets`). Filtrar binarios (2 outcomes), activos, con liquidez.
2. **Precios:** Por cada mercado, CLOB API para orderbook de los dos tokens (YES/NO). Calcular mid o best ask para cada lado.
3. **Detección:**  
   - `sum = price_yes + price_no`  
   - Si `|1 - sum| > ARB_THRESHOLD` (ej. 0.02) + estimación de fees → **oportunidad**.  
   - Si `sum < 1`: comprar ambos (par). Si `sum > 1`: short/venta del par (más complejo; Fase 2 puede ser solo `sum < 1`).
4. **Salida:** Log de oportunidades (mercado, sum, desviación, liquidity) y opcionalmente SQLite para backtest.
5. **Intervalo:** Loop cada N segundos (ej. 10 s). Asyncio para consultar varios mercados en paralelo.

**APIs:** Solo lectura en Fase 1: Gamma (listados) + CLOB (orderbook). No se usa Data API para ejecución.

---

## Fase 2 — Ejecución (implementada)

1. **Tamaño:** Por oportunidad, entre `ARB_MIN_USD_PER_TRADE` y `ARB_MAX_USD_PER_TRADE`, limitado por liquidez en el primer nivel del book. Shares = min(liquidez, MAX_USD / (ask_yes + ask_no)), mínimo 1 share.
2. **Órdenes:** CLOB `create_order` + `post_orders` (batch de 2: YES y NO) con GTD. Opciones por token: `get_tick_size`, `get_neg_risk`, `get_fee_rate_bps` (en paralelo). Precio redondeado al tick del mercado.
3. **Velocidad:** Cliente HTTP persistente para Gamma; `post_orders` para enviar ambas piernas en una sola petición; cooldown por mercado (`ARB_COOLDOWN_SECONDS`) para no re-ejecutar el mismo mercado en N segundos.
4. **Riesgo:** Leg risk si una pierna se llena y la otra no; se registra en log. Cooldown reduce doble ejecución.
5. **Logging:** Mismo estilo que 5m (logs a archivo + consola), en `logs/arb_bot_YYYYMMDD.log`.

---

## Config (.env, prefijo ARB_)

| Variable | Descripción | Ejemplo |
|----------|-------------|---------|
| ARB_THRESHOLD | Mínima desviación \|1 - (yes+no)\| para actuar | 0.02 |
| ARB_FEE_ESTIMATE | Fee estimado (ej. Polygon + CLOB) | 0.01 |
| ARB_SCAN_INTERVAL_SECONDS | Segundos entre escaneos | 10 |
| ARB_MAX_MARKETS_PER_SCAN | Máximo mercados a escanear por ciclo | 50 |
| ARB_MAX_USD_PER_TRADE | Máximo USD por operación de arbitraje | 50 |
| ARB_MIN_USD_PER_TRADE | Mínimo USD por operación (no ejecutar si coste < este) | 5 |
| ARB_ENABLE_EXECUTION | true = colocar órdenes; false = solo log | false |
| ARB_ORDER_EXPIRATION_SECONDS | Validez GTD de las órdenes (now + 60 + este valor) | 120 |
| ARB_COOLDOWN_SECONDS | No volver a ejecutar el mismo mercado antes de N s | 60 |
| ARB_ONLY_BUY_BOTH | Si true, solo oportunidades BUY BOTH (sum < 1) | false |
| ARB_EXCLUDE_BITCOIN | Excluir mercados Bitcoin/crypto del escaneo | true |
| ARB_TOPICS | (Opcional) Filtrar por tema: politics,sports,crypto,weather | (vacío = todos) |

---

## Arquitectura (sin tocar 5m/Telegram)

- **scripts/bots/arb_bot.py:** Punto de entrada. Carga config desde `src.config` (nuevas variables ARB_* en config.py) o desde os.getenv en el propio script para no tocar config de 5m si se prefiere.
- **src:** Usar solo lo que ya existe y sea genérico: `src.utils.format_currency`, `LOG_DIR`, `DATA_DIR`, etc. No importar nada de `place_45_5m` ni `telegram_bot`.
- **APIs:** httpx para Gamma y CLOB (REST); py_clob_client solo para Fase 2 (orden placement). Cliente CLOB creado en arb_bot con las mismas env (POLYMARKET_PRIVATE_KEY, etc.) que el resto del proyecto.

---

## Liquidez y filtros (según artículos)

- Priorizar condiciones con más liquidez (top del book). Evitar mercados con best ask > 0.99 en un lado y < 0.01 en el otro (ilíquido o resuelto).
- Opcional: filtrar por volumen o por tema (Politics, Sports, Weather) vía Gamma (tags/categoría si existe en la API).

---

## Checklist de implementación

- [x] Documentación artículos y trader
- [x] Diseño (este doc)
- [x] Añadir ARB_* a src/config.py
- [x] arb_bot.py: fetcher Gamma (lista mercados binarios vía /markets)
- [x] arb_bot.py: fetcher CLOB (orderbook por token con py_clob_client)
- [x] arb_bot.py: detección YES+NO, umbral + fees, log oportunidades
- [x] (Fase 2) Ejecución BUY BOTH con límite de tamaño, tick_size/neg_risk/fee, post_orders batch
- [x] Ejecución: `python scripts/bots/arb_bot.py` (o `--once` para un solo ciclo)
