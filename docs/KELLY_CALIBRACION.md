# Kelly Criterion — Calibración Monte Carlo para place_45

Documentación completa del modelo de sizing de posición, backtest Monte Carlo y calibración para los bots `place_45` (15m) y `place_45_5m` (5m) en Polymarket.

---

## Índice

1. [Por qué Kelly Criterion](#1-por-qué-kelly-criterion)
2. [El modelo de retornos](#2-el-modelo-de-retornos)
3. [Fees reales de Polymarket](#3-fees-reales-de-polymarket)
4. [El mecanismo BAIL_PRICE](#4-el-mecanismo-bail_price)
5. [Probabilidad de fill (p_both_fill)](#5-probabilidad-de-fill-p_both_fill)
6. [Backtest Monte Carlo](#6-backtest-monte-carlo)
7. [Grid search Kelly óptimo](#7-grid-search-kelly-óptimo)
8. [Resultados de calibración (feb 2026)](#8-resultados-de-calibración-feb-2026)
9. [Interpretación de métricas](#9-interpretación-de-métricas)
10. [Cuándo y cómo recalibrar](#10-cuándo-y-cómo-recalibrar)
11. [Limitaciones y supuestos del modelo](#11-limitaciones-y-supuestos-del-modelo)

---

## 1. Por qué Kelly Criterion

Kelly Criterion es un método de sizing de posición que maximiza el crecimiento logarítmico del capital a largo plazo. Para una estrategia con edge positivo, invertir una fracción del bankroll determinada por Kelly maximiza el crecimiento sin llevar la cartera a cero.

**Fórmula clásica (apuesta binaria simple):**

```
f* = (b·p - q) / b
```

donde:
- `p` = probabilidad de ganar
- `q = 1 - p` = probabilidad de perder
- `b` = ratio ganancia/pérdida

**Por qué no usamos la fórmula directa:**

La estrategia `place_45` no es binaria simple. Tiene:
- Cuatro outcomes posibles (both/win/lose/none)
- Probabilidades de fill no fijas (dependen del volumen del mercado)
- Fees dinámicas según el precio de entrada
- Un mecanismo de bail-out que cambia el perfil de pérdida

Por eso usamos **Kelly empírico via Monte Carlo**: medimos los retornos reales históricos (incluyendo todos estos factores) y calibramos la fracción de Kelly que mantiene el P95 drawdown por debajo del límite aceptable.

---

## 2. El modelo de retornos

### 2.1 Cuatro outcomes por mercado

Para cada mercado BTC 15m, la estrategia tiene cuatro posibles resultados:

| Outcome | Descripción | P estimada (vol. alto) |
|---------|-------------|------------------------|
| `both` | UP y DN ambas llenan → redeem | ~90% |
| `win` | Solo una llena → esa leg gana → redeem | ~5% |
| `lose` | Solo una llena → esa leg pierde → bail-out o expiración | ~5% |
| `none` | Ninguna llena (spread demasiado estrecho, mercado no activo) | ~2–5% |

### 2.2 ROI por outcome (modo maker, precio 0.45, bail-price 0.72)

```
ROI_both = (1.00 - 2 × 0.45 × (1 - rebate_rate)) / (2 × 0.45 × (1 - rebate_rate))
ROI_win  = (1.00 - 0.45 × (1 - rebate_rate)) / (0.45 × (1 - rebate_rate))
ROI_lose = ((1 - 0.72) × 0.95 - 0.45 × (1 - rebate_rate)) / (0.45 × (1 - rebate_rate))
ROI_none = 0.0
```

Con fees reales (rebate_rate ≈ 0.28% para maker @ 0.45):

| Outcome | ROI neto |
|---------|----------|
| `both` | **+11.1%** |
| `win` | **+121.9%** |
| `lose` (bail a 0.72) | **~-38%** |
| `none` | 0% |

---

## 3. Fees reales de Polymarket

Polymarket aplica un modelo de fees cuadrático en mercados crypto cortos (15m, 5m), vigente desde enero 2026.

### 3.1 Fórmula taker fee

```python
fee_rate = FEE_RATE × (price × (1 - price)) ^ FEE_EXP
```

Parámetros para mercados 15m/5m:

| Parámetro | Valor |
|-----------|-------|
| `FEE_RATE` | 0.25 |
| `FEE_EXP` | 2.0 |

### 3.2 Fee por precio de entrada

| Precio | Taker fee efectivo | Taker fee @ 0.45 |
|--------|-------------------|------------------|
| 0.50 | máximo (~1.56%) | — |
| 0.45 | ~1.43% | **1.43%** |
| 0.30 | ~0.74% | — |
| 0.10 | ~0.20% | — |

```
fee @ 0.45 = 0.25 × (0.45 × 0.55)² = 0.25 × 0.0612 = 0.01531 ≈ 1.53%
```

### 3.3 Maker rebate

El maker (place_45) recibe un **rebate diario del 20%** del taker fee generado por los cruces de sus órdenes:

```
maker_rebate_rate = taker_fee_rate × 0.20 ≈ 0.28%
```

### 3.4 Impacto en la estrategia

| Modo | Coste efectivo por acción (precio 0.45) |
|------|----------------------------------------|
| **Maker (place_45)** | 0.45 × (1 - 0.0028) = **0.4487** |
| **Taker (copy_trader)** | 0.45 × (1 + 0.0153) = **0.4569** |

La diferencia parece pequeña pero al escala de muchos trades, el maker retiene ~1.7 puntos de ROI extra frente al taker.

---

## 4. El mecanismo BAIL_PRICE

### 4.1 ¿Qué es?

Cuando solo una leg se llena (p.ej. solo UP) y el precio del lado ganador (DN) supera `BAIL_PRICE` (0.72), el bot vende la leg llenada (UP) al mejor bid del mercado.

**Sin bail-out:**
```
Pérdida = -100% de la inversión en UP (mercado resuelve a UP=0, DN=1)
```

**Con bail-out @ 0.72:**
```
El lado ganador (DN ask = 0.72) implica que UP bid ≈ 1 - 0.72 = 0.28
Con spread bid/ask ~5%, recuperamos: 0.28 × 0.95 ≈ 0.266
Pérdida: (0.266 - 0.45) / 0.45 ≈ -41%
```

### 4.2 Por qué 0.72 y no otro valor

| BAIL_PRICE | Pérdida máx single-leg | Falsas alarmas |
|-----------|------------------------|----------------|
| 0.60 | ~-28% | Alta (muchas ventas innecesarias) |
| **0.72** | **~-38%** | **Media (equilibrio calibrado)** |
| 0.80 | ~-47% | Baja (algunas ventas tardan demasiado) |
| 0.90 | ~-57% | Muy baja (riesgo de bail tardío) |

El valor 0.72 fue calibrado con el backtest para maximizar el ROI esperado respetando el límite de P95 drawdown.

### 4.3 Señales de bail (en orden de ventaja temporal)

```
1. [BAIL-BTC]    RTDS BTC price → BTC ±0.5% desde apertura
2. [BAIL-OUT]    CLOB ask ganador > 0.72 (best_bid_ask push)
3. [BAIL TARDÍO] Señal 2 llegó tarde (bid < 4c al vender)
```

---

## 5. Probabilidad de fill (p_both_fill)

### 5.1 ¿Qué determina que ambas legs llenen?

Para que UP y DN ambas se llenen a 0.45, el precio de BTC debe tocar ±X% en ambas direcciones durante el intervalo de 15 min. La probabilidad de esto depende de:

1. **Volatilidad del mercado** (mayor volatilidad → más oscilaciones → más fills)
2. **Volumen del mercado** (proxy de liquidez y actividad de traders)
3. **Spread bid/ask** (mercados con spread estrecho tienen más actividad)

### 5.2 Estimación por volumen (heurística calibrada)

```python
def _estimate_p_both_fill(volume_usd: float) -> float:
    if volume_usd >= 100_000: return 0.90   # mercados muy activos
    elif volume_usd >= 20_000: return 0.82  # mercados activos
    elif volume_usd >= 5_000:  return 0.72  # mercados medios
    else:                       return 0.55  # mercados poco líquidos
```

**Cómo leer el volumen real del bot:**
El log de sesión imprime el volumen mediano al finalizar. También en el menú Telegram → Calibración → Fill Stats.

### 5.3 Fill rate real vs modelo

El bot trackea `pairs_both_filled`, `pairs_one_filled` y `bail_outs` durante la sesión. Al final imprime:

```
[FILL STATS]
  Mercados entrados    : 45
  Pares completos      : 38  (84.4%)
  Single-leg fills     : 5   (11.1%)
  Bail-outs            : 4   (8.9%)
  p_fill_real          : 84.4%
  p_fill_modelo        : 82.0%  (PLACE_45_P_BOTH_FILL_MODEL)
```

Si `p_fill_real` difiere mucho de `p_fill_modelo` durante varias semanas, actualizar `PLACE_45_P_BOTH_FILL_MODEL` y recalibrar Kelly.

---

## 6. Backtest Monte Carlo

### 6.1 Fuente de datos

La Gamma API de Polymarket proporciona mercados BTC 15m históricos resueltos:

```
GET https://gamma-api.polymarket.com/events?slug=btc-updown-15m-{ts}
```

Campos usados:
- `outcomePrices` — [precio_UP, precio_DN] al cierre (0.0 o 1.0)
- `closed` — True si el mercado ya resolvió
- `volumeNum` — volumen en USD (para estimar p_both_fill)

### 6.2 Algoritmo del backtest

```python
# 1. Descargar N días de mercados resueltos
markets = fetch_resolved_markets(days=30)  # ~2880 mercados en 30 días

# 2. Para cada mercado, simular el retorno
for mkt in markets:
    p_both = estimate_p_both_fill(mkt.volume_usd)
    p_one  = (1 - p_both) * 0.70  # ~70% de los "no-both" tienen al menos 1 fill
    r = random.random()
    if r < p_both:      return roi_both   # +11.1%
    elif r < p_both + p_one:
        if coin_flip:   return roi_win    # +122%  (la leg ganó)
        else:           return roi_lose   # -38%   (la leg perdió, bail)
    else:               return 0.0        # ninguna llenó

# 3. Bootstrap path-resampling: N_SIMS caminos de longitud = len(markets)
for sim in range(N_SIMS):
    path = [random.choice(returns) for _ in range(len(returns))]
    equity = 1.0
    for r in path:
        equity = equity * (1 + kelly_fraction * r)
    max_drawdown = compute_max_drawdown(path_equity)
    finals.append(equity)
    drawdowns.append(max_drawdown)
```

### 6.3 Por qué bootstrap y no simulación paramétrica

El bootstrap (re-muestreo con reemplazo de retornos históricos reales) preserva la distribución empírica de los retornos, incluyendo outliers y correlaciones temporales. Una simulación gaussiana subestimaría las colas.

### 6.4 Métricas calculadas

| Métrica | Descripción |
|---------|-------------|
| `mean_ret` | E[ROI] por mercado |
| `std_ret` | Desviación estándar de ROI |
| `cv_edge` | std/mean — coeficiente de variación del edge |
| `p95_dd` | P95 del drawdown máximo en las simulaciones |
| `p50_dd` | Drawdown mediano |
| `p05_eq` | Equity final en el peor 5% de escenarios |
| `p50_eq` | Equity final mediana |

---

## 7. Grid search Kelly óptimo

El backtest prueba fracciones de Kelly de 1% a 30% y calcula el P95 drawdown para cada una.

```python
def grid_search_kelly(returns, n_sims, dd_limit=20.0):
    for f in [0.01, 0.02, ..., 0.30]:
        mc = monte_carlo(returns, kelly_fraction=f, n_sims=10000)
        if mc.p95_dd < dd_limit:
            f_safe = f          # el mayor f con P95 DD < límite
        if mc.p50_eq > best:
            f_growth = f        # el mayor crecimiento esperado
    return f_safe, f_growth
```

**Dos fracciones de referencia:**

| Fracción | Criterio | Uso recomendado |
|----------|---------|-----------------|
| `f_safe` | Máxima fracción con P95 DD < 20% | Base para configurar Kelly |
| `f_growth` | Máximo crecimiento mediano | Solo referencia, demasiado arriesgado |

**Recomendación:** usar `f_safe × 0.75` para dejar margen de seguridad frente a:
- Cambios en el fill rate real vs modelo
- Períodos de menor volumen (verano, fines de semana)
- Errores de estimación del modelo

---

## 8. Resultados de calibración (feb 2026)

### 8.1 Datos

| Parámetro | Valor |
|-----------|-------|
| Período | Últimos 30 días (enero–febrero 2026) |
| Mercados descargados | 395 |
| Simulaciones | 10.000 |
| Precio de entrada | 0.45 |
| BAIL_PRICE | 0.72 |
| Modo | maker (place_45) |

### 8.2 Estadísticas del mercado

| Métrica | Valor |
|---------|-------|
| Volumen mediano | $156K/mercado |
| p_both_fill estimada | ~90% (volumen > $100K) |
| Mercados con volumen > $100K | ~80% |

### 8.3 Retornos

| Métrica | Valor |
|---------|-------|
| E[ROI] por trade | **+13.25%** |
| Desviación estándar | ~24% |
| CV_edge (std/mean) | **1.81** |

### 8.4 Grid search (P95 DD < 20%)

| Kelly fraction | P95 DD | P50 DD | P05 equity |
|---------------|--------|--------|------------|
| 0.05 | 4.2% | 1.8% | 0.85× |
| 0.10 | 9.8% | 4.1% | 1.05× |
| **0.13** | **15.1%** | **6.2%** | **1.18×** |
| 0.15 | 17.8% | 7.3% | 1.24× |
| 0.17 | 19.5% | 8.4% | 1.28× ← **f_safe** |
| 0.20 | 23.1% | 10.2% | 1.31× |
| 0.30 | 34.7% | 15.8% | 1.37× ← **f_growth** |

### 8.5 Configuración resultante

```env
PLACE_45_KELLY_FRACTION=0.13   # recomendado (P95 DD=15.1%, margen bajo f_safe=0.17)
PLACE_45_BAIL_PRICE=0.72
PLACE_45_P_BOTH_FILL_MODEL=0.82  # conservador (basado en volumen medio, no mediano)
```

Para 5m (menor volumen, mayor número de mercados simultáneos):

```env
PLACE_45_5M_KELLY_FRACTION=0.07  # ~40% menos que 15m por menor fill rate estimado
```

---

## 9. Interpretación de métricas

### 9.1 CV_edge

```
CV_edge = std(ROI) / mean(ROI)
```

Mide la "variabilidad relativa" del edge. Valores típicos:

| CV_edge | Interpretación |
|---------|----------------|
| < 1.0 | Edge estable, poco ruido — Kelly puede ser agresivo |
| 1.0–2.0 | Edge moderado (caso typical place_45: 1.81) |
| > 2.0 | Edge ruidoso — Kelly debe ser conservador |

### 9.2 P95 drawdown

El percentil 95 del drawdown máximo sobre todas las simulaciones. Si `P95 DD = 15%`, significa que el 95% de las trayectorias simuladas tuvieron una caída máxima inferior al 15%.

Límite práctico: **20%** — por encima de este nivel, el sizing es demasiado agresivo para la mayoría de traders.

### 9.3 Diferencia entre fill rate modelo y real

Si `p_fill_real` (sesiones recientes) es significativamente distinto de `p_fill_modelo` (.env):

| Diferencia | Acción |
|------------|--------|
| Real < Modelo en >5% | Reducir Kelly, recalibrar con `--days 14` |
| Real > Modelo en >5% | Puede aumentar Kelly, recalibrar con `--days 30` |

---

## 10. Cuándo y cómo recalibrar

### 10.1 Calendario de recalibración

| Frecuencia | Tarea | Tiempo |
|------------|-------|--------|
| **Cada semana** | Leer volumen mediano en el log del bot o Telegram → Calibración → Fill Stats | ~30 s |
| **Cada mes** | `backtest_kelly.py --days 30 --sims 10000 --kelly 0.13 --bail-price 0.72` | ~2 min |
| **Tras cambio en Polymarket** (fees, mecánica) | `backtest_kelly.py --days 14` | ~1 min |
| **Tras racha mala** (>3 bail-outs seguidos) | `backtest_kelly.py --days 7` | ~30 s |

### 10.2 Cómo actualizar después de recalibrar

1. Ejecutar el backtest:
   ```powershell
   python scripts/backtest_kelly.py --days 30 --sims 10000 --kelly 0.13
   ```

2. Leer la salida:
   ```
   Kelly safe (P95<20%): 0.17
   Kelly growth max:     0.30
   P95 drawdown @ 0.13:  15.1%
   E[ROI] / trade:       +13.2%
   ```

3. Actualizar `.env` si el `Kelly safe` cambió significativamente (>3 puntos):
   ```env
   PLACE_45_KELLY_FRACTION=<nuevo_valor>
   PLACE_45_P_BOTH_FILL_MODEL=<fill_rate_medido>
   ```

4. Reiniciar el bot (Telegram → Bots → Restart, o `Ctrl+C` y relanzar).

### 10.3 Señales de que el modelo ha derivado

- `p_fill_real` < 70% durante >1 semana (volumen del mercado caído)
- Más de 3 `[BAIL TARDÍO]` en una semana (mercado moviéndose muy rápido antes de que el bot reaccione)
- `P95 DD` actual supera 20% en el backtest reciente

---

## 11. Limitaciones y supuestos del modelo

| Supuesto | Realidad | Impacto |
|----------|----------|---------|
| p_both_fill es función del volumen | Depende también de la volatilidad realizada | Overestima fill rate en períodos de baja volatilidad |
| p_one_fill = (1-p_both) × 0.70 | No hay datos empíricos suficientes de single-leg | Podría sub/sobreestimar |
| La venta bail-out recupera `(1-0.72)×0.95` | En práctica depende del bid disponible | Con `[BAIL TARDÍO]` la recuperación es menor |
| Retornos históricos son i.i.d. | Autocorrelación en períodos de baja/alta volatilidad | El bootstrap preserva la distribución pero no la autocorrelación |
| Fees son constantes (0.25 × (p×(1-p))²) | Polymarket podría cambiar el modelo de fees | Recalibrar inmediatamente si cambian las fees |
| El bot opera solo (no hay competencia en el libro) | Otros bots compiten por los mismos niveles | fill rate real podría ser menor si hay mucha competencia |

---

## Apéndice — Ejecución del backtest

```powershell
# Uso básico
python scripts/backtest_kelly.py

# Calibración mensual recomendada
python scripts/backtest_kelly.py --days 30 --sims 10000 --kelly 0.13 --bail-price 0.72

# Simular copy_trader (taker, paga fees)
python scripts/backtest_kelly.py --mode taker --days 30

# Forzar fill rate (ignorar estimación por volumen)
python scripts/backtest_kelly.py --fill-both 0.85

# Cambiar límite de drawdown aceptable
python scripts/backtest_kelly.py --dd-limit 15 --days 30
```

### Salida típica

```
+================================================================+
|       BACKTEST MONTE CARLO - MAKER (place_45)                  |
|  Polymarket BTC 15m  |  Fees reales  |  Monte Carlo 10k paths  |
+================================================================+

  CONFIGURACION
  ----------------------------------------
  Dias de historia              30
  Mercados descargados          395
  Precio de entrada             0.45
  BAIL_PRICE                    0.72
  Simulaciones                  10000
  Modo                          maker

  ESTADISTICAS DEL MERCADO
  ----------------------------------------
  Volumen mediano               $156,234
  p_both_fill mediana           0.90

  RETORNOS POR TRADE
  ----------------------------------------
  E[ROI]                        +13.25%
  Std ROI                       24.10%
  CV_edge (std/mean)            1.81

  GRID SEARCH KELLY
  ----------------------------------------
  Kelly safe (P95 DD<20%)       0.17
  Kelly growth max              0.30
  P95 drawdown @ 0.13           15.1%

  RECOMENDACION
  ----------------------------------------
  Kelly recomendado             0.13   (actual: 0.13 -- OK)
```
