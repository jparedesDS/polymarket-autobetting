# Análisis logs 5m (noche 20→21 feb) — Kelly y configuración actual

Revisión de `logs/bot_5m_20260220.log` y `logs/bot_5m_20260221.log` para sacar conclusiones sobre la config que dejamos (Kelly 10%, 4 mercados, fill 74%, bail 0.68).

---

## 1. Qué se vio anoche

### Config que corrió (no era la actual)
- **20 feb (18:03):** Presupuesto estático $10/mercado, **2 mercados** máx (Exposure limit 2 markets). Sin Kelly en log.
- **21 feb (00:02):** **Kelly 7%**, **3 mercados** máx, $10.24/mercado, 11+11 shares. CLOB $146, reserva auto 79%.

### Fill rate real
- Varias sesiones con **par completo** (UP+DN) en todos los redeems vistos: 5:30, 5:35, 6:00, 6:05, 6:10, 6:15, 6:20.
- En un resumen: **Entrados: 1, ✓ Ambos: 4, ½ Single: 0, ✗ Bail: 0** → Fill real **100%**, Modelo 75%, Δ+25%.
- En otro: **Par completo: 7** (7 mercados con ambos lados llenos). Fill real por encima del modelo.

### Redeems y ganancia estimada
- Redeems OK vía relayer (gasless). Ej.: +$1.40, +$1.40, +$1.40, +$1.40, +$1.10… total est. **~$6.70–$8.90** en la ventana revisada.
- ROI “base $260”: PnL pasó de negativo (-1.5% a -3.5%) a **positivo (+0.27%, +0.46%, +0.70%)** según iban entrando redeems.

### Bail-out
- En logs: **BAIL-OUT Selling DN 7 (UP ask=0.73>0.72)** y **Selling DN 13 (UP ask=0.73>0.72)**. Esa corrida usaba **bail 0.72**, no 0.68. Con **0.68** hubiéramos vendido un poco antes (menos pérdida por reversión).

### Errores
- **Buy: 4 ok 2 err** y **4 ok 4 err** en algunos ciclos (place_order fallos). Posible 429 o red; no afecta a la elección de Kelly.
- Mensaje antiguo **"Wallet reserve: $130 < $151 + $13.40 — skipping"**: era lógica vieja (reserva fija vs CLOB). **Hoy el bot no usa eso**; solo comprueba `clob_bal >= BUDGET_PER_MARKET + 5`.

---

## 2. Recomendaciones para la config actual (Kelly 10%, 4 mercados)

| Parámetro              | Valor actual | Conclusión |
|------------------------|-------------|------------|
| **KELLY_FRACTION**     | 0.10 (10%)  | Mantener. Anoche 7%+3 mercados = 21% exposición era muy conservador; 10%×4 = 40% es sostenible y el fill real anoche fue ≥ modelo. |
| **MAX_MARKETS**        | 4           | Mantener. Permite rotar 4 ventanas sin bloquear entradas. |
| **P_BOTH_FILL_MODEL**  | 0.74        | Mantener. Fill real anoche 100% en las ventanas vistas; 74% sigue siendo un proxy conservador para E[ROI]. |
| **BAIL_PRICE**         | 0.68        | Mantener. Esa noche se usó 0.72; 0.68 reduce pérdida en bails y está calibrado con MC. |
| **BAIL_BTC_PCT**       | 0.35        | Sin cambio. |
| **TAKER_FEE_AT_BAIL**  | 0.011       | Sin cambio. |

### Opcional (si en 1–2 semanas el fill real se mantiene alto)
- Si el **fill real** se mantiene de forma estable **>80%** y el drawdown bajo: se puede subir **KELLY_FRACTION** a **0.12–0.13** (48–52% exposición con 4 mercados). No subir por una sola noche de buen fill.

---

## 3. Qué vigilar en los próximos días

1. **Fill real** en el resumen cada 80 ciclos: Entrados, ✓ Ambos, ½ Single, ✗ Bail y “Fill real: X%”.
2. **Errores de órdenes** (Buy: X ok Y err): si Y crece mucho, revisar rate limits / red.
3. **Session PnL** (esta sesión vs inicio): el ROI de tick puede ser negativo hasta que entren redeems; lo que importa es el resultado al cierre o en resumen.

---

## 4. Resumen en una frase

**La config actual (Kelly 10%, 4 mercados, fill 74%, bail 0.68) está alineada con lo que vimos anoche: fill real alto y redeems correctos; 10% es conservador y sostenible. Mantenerla; solo valorar subir Kelly a 0.12–0.13 si el fill real se mantiene >80% de forma estable.**
