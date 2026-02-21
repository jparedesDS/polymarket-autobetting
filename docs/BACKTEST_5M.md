# Backtest 5m: optimizar profit y saltos de dinero

Flujo para dejar el backtest **alineado con tu dataset y el bot 5m** y elegir el Kelly que mejor compense profit vs drawdown.

---

## 1. Comando recomendado (5m, mismo universo que el dataset)

```powershell
python scripts/backtest_kelly.py --interval 5m --days 60 --fill-both 0.74 --bail-price 0.68 --sims 10000
```

- **--interval 5m** — Mismo tipo de mercados que `place_45_5m` y que tu CSV.
- **--days 60** — Coincide con el dataset de 60 días (más mercados = resultados más estables).
- **--fill-both 0.74** — Fill proxy de tu análisis sobre el CSV (74,6% “ambos ask≥0,45”).
- **--bail-price 0.68** — Igual que en el bot; el backtest ya incluye taker fee en el bail.
- **--sims 10000** — Monte Carlo con 10k caminos para P95 drawdown y tabla de Kelly.

Opcional: **--kelly 0.09** para que marque tu config actual en la tabla y compares.

---

## 2. Qué mirar en la salida (profit y saltos de dinero)

### Tabla Monte Carlo (sección 5)

- **Kelly** — Fracción por mercado (ej. 9% = 0,09).
- **P50 DD / P95 DD** — Drawdown mediano y P95 (el que importa para “no pasarlo mal”).
- **P5 eq / P50 eq** — Multiplicador de equity al final: P5 = mal escenario, P50 = mediano (aquí ves los **saltos de dinero** típicos).
- **MAX SAFE** — Mayor Kelly con P95 DD por debajo del límite (ej. 20%). Prioriza no reventar.
- **MAX GROWTH** — Mayor Kelly que aún cumple el límite; más profit potencial y más riesgo.

Objetivo “profit y saltos” razonable: quedarte entre **MAX SAFE** y **MAX GROWTH**, o justo en **MAX GROWTH** si aceptas el drawdown que marca.

### E[ROI] esperado (sección 2)

- Si **E[ROI] MAKER** es positivo con fill 74% y bail 0,68, el modelo es rentable en expectativa.
- Si es negativo, el backtest ya incluye taker fee en bail; tiene sentido ser más conservador (Kelly más bajo o menos mercados).

### Sensibilidad fill (sección 6)

- Ahí ves cómo cambia el **Kelly seguro** y el **E[ROI]** si el fill fuera 55%, 72%, 82%, etc.
- Con **--fill-both 0.74** el resultado principal ya está alineado con tu proxy de fill.

---

## 3. Límite de drawdown (--dd-limit)

- Por defecto **20%** (P95 DD &lt; 20% = “zona segura” en la tabla).
- Si quieres más agresivo: `--dd-limit 25`.
- Si quieres más conservador: `--dd-limit 15`.

---

## 4. Defaults del bot (profit y fill seguro)

Tras backtest 5m con fill 74% y taker fee en bail, el bot usa por defecto:
- **PLACE_45_5M_P_BOTH_FILL_MODEL=0.74** (proxy dataset; E[ROI] +16.6% en backtest).
- **PLACE_45_5M_KELLY_FRACTION=0.10** (10% por mercado; 4 mercados = 40% exposicion, 60% reserva).

Puedes subir a 0.11-0.12 si el backtest te marca MAX GROWTH mayor y aceptas mas drawdown.

---

## 5. Resumen: “perfecto para nosotros”

1. Ejecutar:
   ```text
   python scripts/backtest_kelly.py --interval 5m --days 60 --fill-both 0.74 --bail-price 0.68 --sims 10000
   ```
2. En la **tabla Monte Carlo**, localizar **MAX SAFE** y **MAX GROWTH**.
3. Para **mejor profit y saltos** sin pasarte de riesgo: usar el **Kelly de MAX GROWTH** (o uno entre MAX SAFE y MAX GROWTH).
4. El bot ya usa por defecto **Kelly 10%** y **fill modelo 74%**; si el backtest te da MAX GROWTH mayor (ej. 14%), puedes poner en `.env`: `PLACE_45_5M_KELLY_FRACTION=0.14`.
5. Si el fill real en el session summary se aleja mucho de 74%, vuelve a correr el backtest con `--fill-both` igual a ese valor.

El backtest ya usa **taker fee en el bail** (1,1%), igual que el bot, así que la comparación es coherente.
