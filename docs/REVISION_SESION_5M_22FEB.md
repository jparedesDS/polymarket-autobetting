# Revisión última sesión 5m — 22 Feb 2026 (log bot_5m_20260222.log)

Comprobación de **secuencial**, **intervalo loop** y **liquidez** según el resumen: *"Lo que reduce single legs es la lógica de entrada (secuencial, intervalo del loop, liquidez), no subir de 2 a 4 mercados."*

---

## 1. Resumen numérico de la sesión

| Métrica | Valor |
|--------|--------|
| **Entrados** | 3 mercados (7:30, 7:35, 7:40) |
| **Par completo** | 0 (ninguno cerró con UP+DN ambos llenos y redeem) |
| **Single leg** | 1 (7:30AM-7:35AM: solo UP llenó) |
| **Bail-out** | 1 (7:35AM-7:40AM: vendió DN al subir UP) |
| **Fill real** | 0% (0 ambos, 1 single, 1 bail) |
| **Órdenes** | 6 ok, 0 err. One-side retry fail: 0 |
| **Redeems** | 1 ok (7:30 ganancia +$3.30), 1 con pérdida estimada -$0.66 (7:35 tras bail) |
| **Relayer** | 429 en primer redeem → fallback on-chain; luego on-chain por cooldown |

---

## 2. Secuencial (ORDER_SIDES_DELAY)

- **Qué hace:** Coloca UP, espera 1,5 s, coloca DN.
- **En log:** En todas las entradas aparece `Done: 2 order(s) placed (secuencial)` y las líneas `[BUY] UP` y `[BUY] DOWN` están separadas ~1–2 s (ej. 13:28:01 UP, 13:28:03 DOWN).
- **Conclusión:** Secuencial se cumplió correctamente. El single leg del 7:30 no fue por falta de secuencial; en ese mercado solo cruzaron la orden UP a 0.45, no la DN.

---

## 3. Intervalo del loop (LOOP_INTERVAL = 3 s)

- **Qué hace:** Un ciclo del bucle cada 3 s; no satura CLOB.
- **En log:** No hay errores de API por rate limit (0 err en órdenes). Los redeems y las entradas a nuevos mercados ocurren en momentos coherentes con un ciclo cada pocos segundos.
- **Conclusión:** El intervalo de 3 s se respetó y no hubo problemas de velocidad/API. No hay indicios de que el loop vaya “lento” en la lógica real.

---

## 4. Liquidez

- **En la entrada:** En las tres entradas (7:30, 7:35, 7:40) el log muestra `REST depth @≤0.45: UP=0.0 DN=0.0 shares (WS fallback)`. Es decir, en el snapshot REST no había tamaño visible a ≤0,45; se usó WS como fallback y no se aplicó el skip por “Depth asimétrica”.
- **Interpretación:** A 0,45 estamos como **makers**: las órdenes se quedan en libro. Que UP=0 DN=0 en depth solo indica que en ese momento no había liquidez a ese precio en la vista REST; el bot entró igual (comportamiento esperado para órdenes limit). En 7:30 solo llenó UP → flujo del mercado cruzó una pata y no la otra (liquidez/timing), no un fallo de configuración.
- **7:35:** Par completo (6 UP + 6 DN); luego UP subió a 0,80 y el bot hizo bail-out vendiendo 5 DN. La liquidez en entrada fue similar (depth 0.0); aquí sí llenaron ambas patas.

**Conclusión:** La liquidez a 0,45 fue escasa o no visible en REST en esas ventanas; el bot actuó como maker. Un mercado dio single leg (7:30) y otro par completo + bail (7:35). No hubo “Depth asimétrica” que saltara entradas; el comportamiento es coherente con libro justo por encima de 0,45.

---

## 5. Relayer y redeem

- Primer redeem (7:30, single leg ganador): **429** del relayer → mensaje "Not possible yet, will retry" y "Relayer límite diario (429) — fallback on-chain". Se redimió por on-chain (+$3.30, gas 0.0118 POL).
- A partir de ahí: "On-chain activado (cooldown 43200s)" → los siguientes redeems fueron por on-chain.
- El -$0.66 corresponde al mercado 7:35 tras el bail (venta de 5 DN a ~0,30; coste 5×0,45).

---

## 6. ¿Todo fue bien?

| Aspecto | ¿Bien? | Notas |
|---------|--------|--------|
| **Secuencial** | Sí | UP → ~1,5 s → DN en todas las entradas. |
| **Loop 3 s** | Sí | Sin errores de órdenes; ciclo estable. |
| **Liquidez** | Neutro / limitada | Depth 0.0 @0,45 en REST; entradas correctas como maker. 1 single leg y 1 par+bail en 3 mercados. |
| **Single legs** | 1 de 3 | Solo en 7:30; en 7:35 par completo y luego bail. Secuencial no evita single leg al 100% si el flujo solo cruza una pata. |
| **Relayer** | 429 → on-chain | Límite relayer; fallback on-chain funcionó. |

En conjunto: **la configuración (secuencial + loop 3 s) se cumplió y no hubo errores de lógica ni de API.** La sesión tuvo 1 single leg (mercado 7:30), 1 par completo con bail (7:35) y relayer al límite (429), cubierto con on-chain. Para intentar menos single legs en ventanas similares, las palancas siguen siendo: **liquidez** (horarios/mercados con más tamaño a 0,45) y, si quieres probar, **subir un poco ORDER_SIDES_DELAY** (ej. 2 s) para dar más margen a que la segunda pata entre en libro; no hace falta subir a 4 mercados para “reducir single legs”.
