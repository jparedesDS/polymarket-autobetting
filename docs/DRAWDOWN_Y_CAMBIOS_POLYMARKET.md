# Drawdown y cambios en Polymarket (5m)

Por qué pueden darse pérdidas fuertes (ej. de $300 a $100) y qué ha cambiado.

---

## 1. Qué ha cambiado en Polymarket (5m)

### Taker fees en mercados 5m (desde 12 feb 2026)

- En **mercados 5 min (y 15 min) crypto** Polymarket aplica **taker fees** para financiar el programa de Maker Rebates.
- **Máximo ~1,56%** de fee efectivo cuando el precio está al 50%.
- La fee depende del precio: a **0,30** (típico en venta bail) ≈ **1,10%**; a 0,45 ≈ 1,53%.

Fuente: [Polymarket – Fees](https://docs.polymarket.com/trading/fees)

### Cómo nos afecta

| Momento | Rol | Fee |
|--------|-----|-----|
| **Entrada** — Limit BUY @ 0,45 | **Maker** | No pagamos; podemos recibir rebate (20% de lo que pagan takers). |
| **Salida bail-out** — SELL al mejor bid | **Taker** | **Sí pagamos** (~1,1% sobre el valor de la venta). |

Cada vez que hacemos bail-out, la venta paga taker fee. **El bot ya incorpora esta fee** en el modelo: E[ROI]/trade y el PnL estimado de cada bail usan `TAKER_FEE_AT_BAIL=0.011` (1,1%). Override en `.env` con `PLACE_45_5M_TAKER_FEE_AT_BAIL` si Polymarket cambia la curva.

---

## 2. Por qué el modelo ya era delicado

En la calibración actual (ver [CALIBRACION_5M.md](CALIBRACION_5M.md)):

- **E[ROI]/trade ≈ -3,26%** con fill rate 67% y bail a 0,68.
- Es decir: la expectativa **por trade** ya era ligeramente negativa.
- La ventaja dependía de:
  - Fill rate **real** mayor que el 67% conservador, y/o
  - Rachas con muchos pares completos.

Cualquier empeoramiento (más bails, fill real más bajo, o fees en la salida) hace que el resultado agregado sea peor.

---

## 3. Posibles causas de un drawdown fuerte ($300 → $100)

Un drawdown de ese tamaño puede deberse a una o varias de:

### A) Racha de bails

- Si muchos mercados acaban en **solo una pierna llena + bail** (y pocos pares completos), cada bail es una pérdida (~-32% a -33% con fee).
- Con 4 mercados en paralelo y varios bails seguidos, el balance cae rápido.
- **No es un bug**: es el perfil de la estrategia cuando el fill rate real es bajo o la suerte es mala.

### B) Fill rate real por debajo del modelo (67%)

- Menos “par completo” y más “una pierna + bail”.
- Posibles motivos:
  - Más competencia en 0,45 (otros bots / liquidez).
  - BTC con poca oscilación en la ventana 5m (el mercado no toca 0,45 en ambos lados).
  - Menor volumen o peor liquidez en 5m.

### C) Taker fees en cada bail (cambio reciente)

- Desde **12 feb 2026** cada venta en bail-out paga taker fee (~1,1% a precio ~0,30).
- Por trade no es enorme, pero en muchas salidas bail suma y empeora un poco más un resultado ya negativo.

### D) Condiciones de mercado

- Volatilidad muy alta → más bails (un lado se dispara y cruzamos 0,68).
- Volatilidad muy baja → menos pares completos (el mercado no reprecian ambos lados a 0,45).
- En ambos extremos el resultado puede ser peor que en condiciones “normales”.

---

## 4. Qué sabemos y qué no

| Pregunta | Respuesta |
|----------|-----------|
| ¿Polymarket cambió algo que nos perjudica? | **Sí**: taker fees en 5m desde 12 feb 2026; nosotros somos taker en el bail-out. |
| ¿El bot está mal configurado? | No necesariamente: el modelo ya asumía E[ROI] ligeramente negativo y pérdidas en bails. |
| ¿Es “normal” un drawdown así? | Puede serlo en una racha mala + fill bajo + fees: la estrategia tiene varianza y riesgo de drawdown. |
| ¿Cómo confirmar la causa? | Revisar en logs/session summary: **Fill real** vs 67%, número de **bail-outs** y de **Redeems** (pares completos). |

---

## 5. Qué hacer a partir de aquí

1. **Revisar métricas de la sesión**  
   - En el session summary: **Fill real** (Entrados / ✓ Ambos / ½ Single / ✗ Bail).  
   - Si Fill real \< 50% o muchos más bails que “Ambos”, el drawdown es coherente con el modelo.

2. **Opciones de ajuste (si sigues operando)**  
   - **BAIL_PRICE** más alto (ej. 0,70): menos bails pero venta más cara cuando salgas.  
   - **KELLY** más bajo: menos tamaño por mercado y menor exposición.  
   - **P_BOTH_FILL** más bajo en el modelo si crees que el fill real ha bajado (solo afecta al log/estimaciones).

3. **Documentación oficial**  
   - Fees: https://docs.polymarket.com/trading/fees  
   - Changelog: https://docs.polymarket.com/changelog  
   - Maker Rebates: https://docs.polymarket.com/market-makers/maker-rebates  

4. **Backtest / dataset**  
   - Volver a ejecutar `backtest_kelly.py` y/o `download_dataset.py` + análisis con datos recientes para ver fill rate y distribución de resultados con las condiciones actuales.

---

## Resumen

- **Cambio claro**: taker fees en 5m desde 12 feb 2026; nosotros pagamos en cada **venta** (bail-out).
- **Modelo base**: E[ROI] ya era ~-3,26% por trade; las pérdidas en bails son esperadas.
- **Drawdown $300 → $100**: compatible con racha de bails + fill real bajo + efecto de las fees; no implica por sí solo un fallo del bot, pero sí que la estrategia está en un régimen muy ajustado y sensible a condiciones y suerte.
- Revisar Fill real y número de bails en los logs/summary es la forma de confirmar por qué ha pasado.
