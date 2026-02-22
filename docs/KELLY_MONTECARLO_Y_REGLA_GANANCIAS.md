# Kelly, Monte Carlo y regla para ganancias estables

Respuestas directas: cómo está implementado, si se actualiza con el dinero y cómo intentar ganar poco a poco de forma sostenible.

---

## 1. ¿Las apuestas siguen la teoría de Kelly y Monte Carlo?

**Sí**, en dos niveles:

### En el bot (en vivo)
- El **tamaño por mercado** es **Kelly empírico** si `PLACE_45_5M_MAX_BUDGET_PER_MARKET=0`:  
  `BUDGET_PER_MARKET = balance × KELLY_FRACTION` (mín $5).  
  Si `PLACE_45_5M_MAX_BUDGET_PER_MARKET>0` (ej. 12), la apuesta es **fija** (6+6 USD); la reserva sigue usando la fórmula Kelly.
- La **fracción** `KELLY_FRACTION` (ej. 0.06 = 6%) la pones tú en `.env`.  
  **No** se calcula sola en vivo; se elige a partir del backtest (ver abajo).
- El bot usa esa fracción fija y, con el balance actual, calcula cuánto apostar por mercado y cuántas shares UP/DN. Eso es la aplicación práctica de “Kelly” (tamaño proporcional al bankroll).

### En el backtest (calibración)
- El script **`backtest_kelly.py`** usa **Monte Carlo** (miles de caminos de equity) con los retornos históricos (both/win/lose/bail, fees reales).
- Hace un **grid search** de la fracción de Kelly: prueba 1%, 2%, …, 30% y busca:
  - **Kelly “seguro”**: mayor f* tal que el **P95 drawdown** quede por debajo de un límite (ej. 20%).
  - **Kelly “max-growth”**: f* que maximiza la mediana de equity al final.
- La **recomendación** que ves al final del script es algo del tipo:  
  “Para P95 &lt; 20%, usa `PLACE_45_5M_KELLY_FRACTION=0.06`”.

**Resumen:** La teoría es Kelly (tamaño proporcional al bankroll) + Monte Carlo (para elegir una f* que controle drawdown). En vivo solo usas esa f*; el bot no vuelve a calcular la “fracción óptima” en tiempo real.

---

## 2. ¿Se actualiza automáticamente cuando sube o baja el dinero?

**Sí.** El **tamaño por mercado** (en $ y en shares) se recalcula cada vez que el bot obtiene un balance actualizado:

| Momento | Qué pasa |
|--------|----------|
| **Arranque** | Lee balance (MetaMask o CLOB) → `apply_kelly_sizing(balance)` → calcula BUDGET_PER_MARKET, SHARES_UP, SHARES_DOWN. |
| **Tras cada redeem** | Refresca balance CLOB → `_update_kelly_from_balance(clob_bal)` → mismo recálculo. |
| **Tras un bail-out** | Refresca balance → `_update_kelly_from_balance(clob_bal)`. |
| **Cada ~80 ciclos** (resumen de sesión) | Vuelve a leer balance y llama `_update_kelly_from_balance(clob_bal)`. |
| **Barrido on-chain horario** | Tras redeems del barrido, refresca balance y recalcula Kelly. |

Fórmula que se aplica siempre (con tu `KELLY_FRACTION` y `MAX_MARKETS`):

- `budget = balance × KELLY_FRACTION` (con mín 5$ y cap si lo tienes).
- `SHARES_UP / SHARES_DOWN` según ese budget y el precio (0.45).
- Reserva: `MIN_WALLET_RESERVE = balance × (1 - KELLY_FRACTION × MAX_MARKETS)`.

Así, **si subes de dinero**, el presupuesto por mercado y las shares suben; **si bajas**, bajan. La **fracción** (6%, 10%, etc.) no cambia hasta que la modifiques en `.env` o recalibres con el backtest.

---

## 3. Regla práctica para intentar ganar poco a poco de forma estable

Objetivo: **reducir riesgo de rachas malas** y **crecer con el tiempo** sin pasarse de tamaño.

### 3.1 Usar un Kelly “seguro” (no el máximo)
- En el backtest, **no** uses el “Kelly max-growth”; usa el **Kelly que cumple P95 drawdown &lt; 20%** (o 15% si quieres más conservador).
- En `.env`: `PLACE_45_5M_KELLY_FRACTION` = ese valor (ej. 0.06).  
  Ejemplo: si el script dice “Kelly seguro = 6%”, pon `0.06` y no subas a 10% o 15% “por ganar más”.

### 3.2 Mantener el fill real alto
- Las pérdidas fuertes vienen sobre todo de **single-leg** (solo UP o solo DN llena).  
  Con **ORDER_SIDES_DELAY** (secuencial UP → pausa → DN), loop 3 s y redeem cada 60 s ya estás ayudando a que el fill real se acerque al modelo.
- En `.env`: **P_BOTH_FILL_MODEL** alineado con lo que ves en el resumen (Fill real).  
  Si el fill real es 70%, pon 0.70; si es 75%, 0.75. Así el E[ROI] que calcula el bot es creíble y no te expones como si el fill fuera 90%.

### 3.3 Recalibrar cada cierto tiempo
- Cada **varias semanas** (o cuando cambie mucho la liquidez / volatilidad):
  1. Descargar datos recientes: `download_dataset.py` (o usar CSV que ya tengas).
  2. Ejecutar:  
     `python scripts/tools/backtest_kelly.py --interval 5m --days 30 --sims 5000 --kelly 0.06 --dd-limit 20`
  3. Mirar la línea “Kelly max-safe (P95&lt;20%)” y, si es menor que tu 0.06, **bajar** `PLACE_45_5M_KELLY_FRACTION` a ese valor. Si es mayor (ej. 0.08) y el fill real sigue &gt;70%, puedes **subir** un poco (ej. a 0.07).

### 3.4 No subir tamaño “por una buena racha”
- Si en una tarde el fill real es 90% y ganas: **no** subas Kelly o MAX_MARKETS al día siguiente.  
  Espera a tener **varias semanas** con fill real estable &gt;70–75% antes de subir un poco la fracción (ej. de 0.06 a 0.07).

### 3.5 Resumen en una frase
**“Usar el Kelly seguro del Monte Carlo, mantener fill real alto (secuencial UP/DN, P_BOTH_FILL alineado con la realidad) y recalibrar cada varias semanas; no subir tamaño por una racha corta.”**  
Eso es la regla para intentar ganancias poco a poco y estables, dentro de lo que permite el modelo y el mercado.

---

## Comando rápido para recalibrar Kelly (5m)

```bash
python scripts/tools/backtest_kelly.py --interval 5m --days 30 --sims 5000 --kelly 0.06 --dd-limit 20 --bail-price 0.68
```

Al final verás algo como “Kelly max-safe (P95&lt;20%) = 0.06” (o el valor que salga). Ese es el que conviene usar en `PLACE_45_5M_KELLY_FRACTION` para priorizar no volver a caer fuerte.
