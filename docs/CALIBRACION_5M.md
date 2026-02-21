# Calibración bot 5m (place_45_5m)

Resumen de parámetros, por qué las pérdidas en bail son normales y cómo revisar el dataset.

---

## ¿El 0.68 (BAIL_PRICE) está bien?

**Sí.** Está calibrado así:

- **Monte Carlo** (10k paths, ~1232 mercados BTC 5m, 60 días): salir a **0.68** preserva mejor el bankroll que 0.72.
- A 0.68 el perdedor se vende a ~**0.30–0.32**; a 0.72 cae a ~0.26–0.28.
- En las simulaciones, la **reversión** (mercado vuelve y llenaría el par) desde 0.68 es **<8%** de los casos.

Override en `.env`: `PLACE_45_5M_BAIL_PRICE=0.68` (por defecto ya es 0.68 en código).

---

## ¿Es normal perder en estos trades (bail-out)?

**Sí.** El modelo ya lo asume:

| Escenario | Probabilidad (modelo) | ROI aproximado |
|-----------|------------------------|---------------|
| **Ambas legs llenan** (par completo) | **67%** (P_BOTH_FILL) | **+11.1%** |
| **Solo una llena** → bail-out | **26%** (con fill 74%) | **~-33%** (vende ~0.30 neto, taker fee incl.) |

El **E[ROI]/trade** que ves en el log es una mezcla de ambos. Con **fill 74%** (proxy dataset 5m) y bail 0.68 con taker fee:

- E[ROI] ≈ **+16.6%** por trade (backtest con `--fill-both 0.74`).
- Default del bot: **P_BOTH_FILL_MODEL=0.74**, **KELLY=10%** (4 mercados → 40% exposición, 60% reserva). La ventaja viene de que en la práctica el **fill rate real** puede ser mayor que el 67% conservador, y/o de rachas donde hay muchos pares completos. Las **pérdidas en bails son esperadas**; lo que importa es el resultado agregado (sesión/semana) y el drawdown.

Si quieres ser más conservador: sube `PLACE_45_5M_BAIL_PRICE` (ej. 0.70) → vendes más caro pero disparas menos bails; o baja `PLACE_45_5M_P_BOTH_FILL_MODEL` si crees que el fill real es menor.

---

## Revisar / actualizar el dataset

El dataset se usa para calibrar **BAIL_BTC_PCT** y **BAIL_PRICE** (y el script incluye análisis de umbrales).

1. **Generar dataset 5m (últimos 60 días):**
   ```powershell
   python scripts/download_dataset.py --days 60 --interval 5m
   ```
   Salida por defecto: `data/dataset_5m_60d.csv`.

   Por defecto el script ejecuta un **análisis** (correlación BTC→resultado, precisión BAIL_BTC_PCT y BAIL_PRICE, sugerencias para `.env`). Para omitirlo: `--no-analyse`.

2. **Solo Binance + Gamma (sin CLOB, más rápido):**
   ```powershell
   python scripts/download_dataset.py --days 60 --interval 5m --skip-clob
   ```
   No tendrás columnas de ask máximo CLOB; sirve para BAIL_BTC_PCT.

Si tras revisar el análisis quieres cambiar algo: `PLACE_45_5M_BAIL_BTC_PCT` (default 0.35), `PLACE_45_5M_BAIL_PRICE` (default 0.68). Datos existentes: `data/dataset_5m_60d.csv`.

---

## Polymarket: APIs y “refresco más rápido”

Documentación oficial: [Polymarket Changelog](https://docs.polymarket.com/changelog), [Market Data](https://docs.polymarket.com/market-data/overview).

Cosas relevantes para el bot 5m:

- **WebSocket CLOB:** sin límite de 100 tokens; campo `initial_dump` para estado inicial del book al suscribirse. El bot ya usa WS con `custom_feature_enabled` y best bid/ask por push.
- **Rate limits:** aumentados (POST/DELETE orders, etc.). Menos riesgo de throttling si se hacen muchas órdenes/redeems.
- **Mercados 5m:** taker fees activos (misma curva que 15m; pico ~1.56% a 50%). El bot opera como **maker** (órdenes limit 0.45), así que no paga taker en esas entradas.
- **Matching engine:** reinicios semanales (lunes 20:00 ET, ~90 s). La API puede devolver HTTP 425 durante el reinicio.

Si Polymarket “refresca más rápido” en la UI o en datos, en nuestro lado lo que importa es: (1) WS CLOB para precios en tiempo real, (2) RTDS para BTC. No hay que cambiar lógica por “refresco más rápido” salvo que quieras reducir aún más el intervalo del loop (ya está en 0.25 s) o revisar timeouts de HTTP/WS si la documentación anuncia cambios de latencia concretos.

---

## ¿Por qué hubo X bails? ¿Estamos preparados?

**Los bails no se deben a ningún cambio de código reciente.** Son el mecanismo de stop-loss cuando solo una pata (UP o DN) se llenó y el mercado se va en contra:

| Señal | Condición | Qué hace |
|-------|-----------|----------|
| **BAIL-BTC** | BTC se movió ≥ `BAIL_BTC_PCT` (0.35%) en contra de la pata que tienes | Vende antes de que el libro CLOB reprecie (RTDS va más rápido) |
| **BAIL-OUT** | El ask del lado ganador ≥ `BAIL_PRICE` (0.68) y la otra pata = 0 | Vende al mejor bid (~0.30 neto con taker fee) |

Si ves "3 bails" en una sesión: en 3 mercados solo se llenó una leg y se disparó una de las dos señales. Es **esperado**; el modelo asume ~20–26% de trades en bail con pérdida ~-33%. La ganancia viene de los pares completos (~+11%).

**¿Estamos preparados?** Sí:
- **Umbrales calibrados:** 0.68 (Monte Carlo + dataset 5m), 0.35% BTC.
- **Doble capa:** RTDS (adelantado) + CLOB (confirmación).
- **Ejecución:** cancel + sell en paralelo; alertas Telegram si falla la venta.
- **Doc:** este archivo y [REDEEM_RELAYER](REDEEM_RELAYER.md), [EVITAR_429_RELAYER](EVITAR_429_RELAYER.md).

Para ver en el log si cada bail fue por BTC o por libro: busca `[BAIL-BTC]` vs `[BAIL-OUT]` en `logs/bot_5m_YYYYMMDD.log`.

---

## Análisis de logs en vivo

Tras revisar los logs de la noche 20→21 feb: fill real **100%** par completo en las ventanas vistas, redeems OK, 2 bails con bail 0.72 (ahora usamos 0.68). La config **Kelly 10%, 4 mercados, fill 78%, bail 0.68** está alineada y es sostenible. Detalle: [LOGS_ANALISIS_KELLY_5M.md](LOGS_ANALISIS_KELLY_5M.md).

---

## Resumen

| Pregunta | Respuesta |
|----------|-----------|
| ¿0.68 está bien? | Sí; calibrado con Monte Carlo + dataset 5m. |
| ¿Perder en bails es normal? | Sí; el modelo asume ~33% bails con ~-32% y 67% pares completos con +11%. |
| ¿Revisar dataset? | `python scripts/download_dataset.py --days 60 --interval 5m --analyse` y revisar sugerencias de `.env`. |
| ¿Qué sacar de los logs? | Ver [LOGS_ANALISIS_KELLY_5M.md](LOGS_ANALISIS_KELLY_5M.md) (recomendaciones y qué vigilar). |
| Polymarket “más rápido” | WS sin límite 100 tokens, rate limits mayores, 5m con taker fees; el bot ya usa WS y es maker. |
