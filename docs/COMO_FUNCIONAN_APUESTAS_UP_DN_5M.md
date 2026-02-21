# Cómo funcionan las apuestas UP y DN (bot 5m)

Explicación de cómo el bot genera y coloca las órdenes, por qué apuesta **a los dos lados** (UP y DN) y cómo encaja con el modelo (Kelly, fill, bail).

---

## 1. ¿A qué apostamos? (mercado binario)

Cada mercado 5m es del tipo **"Bitcoin Up or Down - [ventana 5 min]"**:

- **UP**: gana si BTC sube en esa ventana.
- **DN (Down)**: gana si BTC baja o igual.

Al cierre, **solo uno** gana: el ganador paga **1 $/share**, el perdedor **0 $/share**.  
Es un binario: UP + DN = 1 (en precios eficientes).

---

## 2. ¿Apuesta a los dos o solo a uno?

**Siempre apuesta a los dos (UP y DN).**

En cada mercado elegido, el bot coloca **dos órdenes limit** en paralelo:

| Orden | Lado | Precio | Tamaño (shares) |
|-------|------|--------|------------------|
| 1     | **UP**  | **0.45** | `SHARES_UP`  |
| 2     | **DOWN**| **0.45** | `SHARES_DOWN` |

- **Precio fijo:** 0.45 $ por share en ambos (variable `PRICE = 0.45` en código).
- **Tamaño:** 50% del presupuesto del mercado a UP y 50% a DN:
  - `SHARES_UP   = (BUDGET_PER_MARKET × 0.50) / 0.45`
  - `SHARES_DOWN = (BUDGET_PER_MARKET × 0.50) / 0.45`
- `BUDGET_PER_MARKET` lo da **Kelly** desde el balance CLOB (p. ej. 10% del balance → con 4 mercados máx = 40% exposición).

No hay “elección” de lado: en cada mercado intentamos **comprar los dos lados al mismo precio 0.45** y con el mismo presupuesto por lado.

---

## 3. ¿Por qué a los dos? (estrategia “par completo”)

La idea es **no apostar direccional**, sino capturar un **edge de precios**:

- Pagamos **0.45 + 0.45 = 0.90** por 1 share UP + 1 share DN.
- Al resolver, uno paga 1 $ y el otro 0 $ → recibimos **1 $** por cada par.
- **Beneficio por par:** 1 − 0.90 = **0.10 $** → **+11.1%** sobre el coste (eso es el “edge si ambos” del log).

Eso solo se cumple si **nos llenan las dos órdenes** (par completo). Si solo nos llenan una (UP o DN), tenemos riesgo direccional y por eso existe el **bail-out** (vender el perdedor cuando el ganador ya está caro).

Resumen:

- **Objetivo:** que llenen **UP y DN** a 0.45 → par completo → +11.1%.
- **Modelo:** probabilidad de que llenen ambos ≈ **74%** (`P_BOTH_FILL_MODEL`); el resto son casos “solo un lado” → bail con pérdida limitada.

---

## 4. ¿Se generan bien según el modelo?

**Sí.** La generación de apuestas está alineada con el modelo:

1. **Precio único 0.45**  
   Mismo en UP y DN; el edge del modelo (11.1% en par completo) se calcula con ese precio.

2. **Reparto 50% UP / 50% DN**  
   `PCT_UP = 0.50`, `PCT_DOWN = 0.50` → mismo capital por lado y mismo número de shares por lado (salvo redondeo a entero). Así se maximiza el número de “pares” si ambos llenan.

3. **Tamaño por Kelly**  
   `BUDGET_PER_MARKET = balance_clob × KELLY_FRACTION` (con cap opcional).  
   De ahí salen `SHARES_UP` y `SHARES_DOWN`; el E[ROI] del log usa ese mismo presupuesto y el mismo `P_BOTH_FILL_MODEL` (74%) y bail (0.68, taker fee).

4. **Colocación en paralelo**  
   Las dos órdenes (UP y DN) se envían a la vez (`asyncio.gather`) para reducir el riesgo de que solo se llene una por retraso.

5. **Comprobación de liquidez (depth)**  
   Antes de apostar se mira que haya liquidez **en ambos** lados a ≤0.45. Si un lado tiene liquidez y el otro no, **no se apuesta** en ese mercado (se evita entrar solo en UP o solo en DN por asimetría del libro).

---

## 5. ¿Apuesta “bien” siempre?

- **Intención:** sí. La lógica es consistente: mismo precio, mismo tamaño por lado, solo mercados donde hay liquidez en ambos, y tamaño según Kelly.
- **En la práctica** puede pasar:
  - **Solo se llena un lado** (one-sided fill): la orden del otro lado no cruza. Entonces tienes exposición (solo UP o solo DN) y el bot aplica **bail-out** si el lado ganador supera 0.68 (o señal BTC 0.35%) para vender el perdedor y limitar pérdidas.
  - **Una orden falla** (API, 429, etc.): el bot **reintenta una vez** la pata fallida. Si el retry falla, **cancela la orden colocada** y en el siguiente ciclo vuelve a intentar ambas; así se evita one-sided por fallo de API.

Resumen: “apuesta bien” en el sentido de que **siempre intenta apostar a los dos** y el tamaño/precio siguen el modelo; **One-sided por fallo de API** → retry + cancelar la única orden. **One-sided por mercado** → bail-out; no evitable sin órdenes atómicas.

---

## 6. Flujo resumido (por mercado)

1. Se elige un mercado 5m (slug `btc-updown-5m-<ts>`), que aún no tenga órdenes vivas ni posición.
2. **Depth check:** liquidez suficiente en UP y DN a ≤0.45; si no, se salta.
3. **Colocar:**  
   UP y DN en **paralelo** (máxima velocidad). Si solo una se coloca (fallo API): **retry** de la pata fallida; si sigue fallando, **cancelar** la orden colocada y reintentar el par en el siguiente ciclo.
4. Si **ambos llenan** → par completo; al resolver se hace **redeem** → +11.1% por par.
5. Si **solo uno llena** → si el otro lado se dispara (ask ≥ 0.68 o señal BTC) → **bail-out** (vender el perdedor).
6. Al cierre del mercado, **redeem** de lo que tengas (ganador paga 1 $/share; el perdedor ya vendido en bail si aplicó).

---

## 7. Parámetros clave (resumen)

| Concepto | Valor | Uso |
|----------|--------|-----|
| Precio órdenes | **0.45** | Mismo para UP y DN (PRICE en código). |
| Reparto presupuesto | **50% UP / 50% DN** | PCT_UP, PCT_DOWN → mismo número de shares por lado. |
| Presupuesto por mercado | **Kelly** | BUDGET_PER_MARKET = balance × KELLY_FRACTION (ej. 10%). |
| Probabilidad “ambos llenan” | **74%** (modelo) | P_BOTH_FILL_MODEL; usado en E[ROI] y backtest. |
| Bail (vender perdedor) | **0.68** | BAIL_PRICE; cuando el ganador ask ≥ 0.68 (o señal BTC). |

Todo esto está documentado y alineado en el código (place_45_5m.py) y en los docs de calibración (CALIBRACION_5M.md, LOGS_ANALISIS_KELLY_5M.md).
