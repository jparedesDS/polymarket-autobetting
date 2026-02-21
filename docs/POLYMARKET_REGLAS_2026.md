# Polymarket: reglas 2026 y cómo está este proyecto

Referencia: artículo *How to build a Polymarket bot (after new rules edition)* y cambios oficiales (feb 2026).

---

## 1. Qué cambió en Polymarket

### Eliminación del delay de 500 ms para takers (18 feb 2026)

- Antes: las órdenes **taker** esperaban 500 ms antes de ejecutarse; los makers podían cancelar en ese margen.
- Ahora: ejecución **inmediata**. Un loop cancel/replace lento (>200 ms) implica adverse selection (te cruzan antes de actualizar).

### Fees dinámicos en mercados crypto (ene 2026)

- Mercados **5m y 15m crypto** tienen **taker fee** dinámico:
  - `fee = C × 0.25 × (p × (1-p))²`
  - Máximo ~1,56% en p = 0,50; casi 0 en extremos.
- **feeRateBps obligatorio en la firma**: si la orden no incluye `feeRateBps` (o no coincide con el rate actual), la CLOB **rechaza** la orden en mercados con fee.

### Nueva meta: ser maker, no taker

- **Makers**: 0% fee, rebates diarios (USDC).
- **Takers**: pagan la curva de fee; a 50% necesitas >1,56% edge solo para cubrir la fee.

---

## 2. Cómo encaja este proyecto

| Requisito del artículo | En este repo |
|------------------------|--------------|
| **WebSocket, no REST** para libro | ✅ `WSBookFeed` (orderbook) y `WSBtcPriceFeed` (precio BTC). |
| **Incluir feeRateBps en la firma** | ✅ `get_fee_rate_bps()` + `OrderArgs(fee_rate_bps=...)` en todos los scripts que colocan órdenes (place_45_5m, place_45, copy_trader, telegram_bot). |
| **Consultar fee antes de cada orden** | ✅ Se llama a la API `GET /fee-rate?token_id=...` (o `client.get_fee_rate` si existe) en cada `place_order` / sell / buy; no se hardcodea. |
| **Ser maker** | ✅ place_45/place_45_5m: órdenes **límite** a 0,45 (maker); copy_trader es taker por diseño. |
| **Loop cancel/replace <100 ms** | ❌ No implementado. Estrategia actual: colocar al inicio de ventana y mantener; no HFT. |

Detalle de fees en el modelo: [DRAWDOWN_Y_CAMBIOS_POLYMARKET.md](DRAWDOWN_Y_CAMBIOS_POLYMARKET.md).

---

## 3. Implementación técnica

### Módulo `src/bot/fee_rate.py`

- **`get_fee_rate_bps(token_id, client=None)`**: devuelve la fee en basis points.
  - Si el `ClobClient` tiene `get_fee_rate`, lo usa.
  - Si no, hace `GET https://clob.polymarket.com/fee-rate?token_id=...`.
  - 404 o error → devuelve `0` (mercado sin fee o fallo de red).

### Dónde se usa

En todos los sitios que construyen `OrderArgs` y llaman a `create_order` / `post_order`:

- **place_45_5m.py**: `place_order` (BUY), SELL en bail.
- **place_45.py**: `place_order` (BUY), `sell_at_bid` (SELL).
- **copy_trader.py**: SELL al bid y BUY (place_buy).
- **telegram_bot.py**: `_sell_at_bid` (SELL).

Patrón: `fee_bps = get_fee_rate_bps(token_id, client)` y `OrderArgs(..., fee_rate_bps=fee_bps)`.

### Caché (optimización)

`get_fee_rate_bps` guarda en memoria el resultado por `token_id` con TTL de 2 minutos. En una misma ventana 5m (o al hacer BUY + posible SELL bail del mismo token) se reutiliza el valor y se evitan GETs repetidos a la API.

### Hint cuando la CLOB rechaza por fee

Si el mensaje de error de una orden contiene palabras relacionadas con fee (`fee`, `feerate`, `bps`, etc.), se escribe en log una línea extra:

```
  → Posible rechazo por fee: consultar GET /fee-rate?token_id=... o esperar a que expire la caché (2 min) si Polymarket cambió el rate.
```

Así se depura antes si un fallo viene de un rate desactualizado o de caché. Usado en place_45_5m, place_45, copy_trader y telegram_bot.

### Log de debug

Cuando la fee es distinta de cero, se escribe un log a nivel DEBUG con `fee_rate_bps` y el token (véase `src/bot/fee_rate.py`). Útil para confirmar que en mercados 5m/15m se está enviando la fee correcta.

---

## 4. Estilo HFT (cancel/replace &lt;100 ms) vs nuestro Kelly / maker

El artículo recomienda para bots agresivos un **loop cancel/replace &lt;100 ms**: monitorizar precio (Binance WS), cancelar órdenes obsoletas y colocar nuevas al instante. Eso es **estilo HFT** (high-frequency): muchas cancelaciones y reposiciones por minuto, latencia mínima, servidor colocado.

### ¿Cuadra con nuestro Kelly Monte Carlo y maker?

**No.** Nuestra estrategia está pensada así:

| Nuestro diseño | Estilo HFT del artículo |
|----------------|-------------------------|
| **Maker** con órdenes **límite a 0,45** al inicio de la ventana (5m o 15m). | Maker que **actualiza precios** constantemente (90–95¢ cerca del cierre, T-10s). |
| **Kelly empírico** vía Monte Carlo: sizing y calibración a partir de **probabilidades de fill** y **outcomes** (both / win / lose / none), con bail y fees. | Edge por **velocidad**: ser el primero en poner liquidez al lado ganador cuando la dirección está ~85% clara. |
| **Una colocación** por ventana (o retry si falla una pierna); no cancel/replace continuo. | **Cancel/replace continuo** para no quedarte con quotes “stale” (adverse selection ahora que no hay 500 ms). |
| Drawdown y ROI calibrados con **fill rate**, **bail price** y **número de mercados**. | Rentabilidad por **spread + rebates** y por **fill rate** en órdenes muy tardías. |

El **Kelly y el Monte Carlo** que usamos (ver [KELLY_CALIBRACION.md](KELLY_CALIBRACION.md)) asumen:

- Entrada a **precio fijo** (0,45) y **una** decisión de tamaño por ventana.
- Cuatro resultados: both, win, lose, none, con probabilidades y ROI por resultado.
- Maker: 0% fee, rebate; bail con taker fee.

Introducir un loop cancel/replace &lt;100 ms y una lógica tipo “T-10s a 90–95¢” **cambiaría el modelo**:

- Habría que **recalibrar** probabilidades de fill y momentos de entrada.
- El edge pasaría a ser más **latencia/velocidad** que solo “precio 0,45 y esperar”.
- Requeriría infra (VPS de baja latencia, posiblemente Rust) y más complejidad operativa.

**Conclusión:** Nuestro enfoque (maker a 0,45 + Kelly Monte Carlo) es **consistente** con las reglas 2026 (feeRateBps, WebSocket, ser maker) y **no necesita** el estilo HFT para cumplirlas. El HFT sería una **estrategia distinta**, no una mejora directa del mismo bot.

**Piloto 15m late-maker:** El script `scripts/place_late_15m.py` implementa la variante “una orden al lado ganador cerca del cierre (T-20s a 90–95¢)” para mercados BTC 15m. Está **desactivado por defecto** (`PLACE_LATE_15M_ENABLED=false`); no se lanza desde run_all ni watchdog. Ver docstring del script y variables de entorno `PLACE_LATE_15M_*`.

---

## 5. Resumen

- **Objetivo cumplido**: las órdenes llevan `feeRateBps` en la firma y la fee se consulta por token; no se hardcodea. Compatible con las reglas de feb 2026 sin cambiar la lógica de horarios, depth, bail ni redeem.
- **Hint de fee**: si la CLOB rechaza y el error menciona fee, se muestra en log un mensaje para revisar `/fee-rate` o la caché.
- **HFT**: el loop cancel/replace &lt;100 ms y la estrategia T-10s son otra familia de estrategias; no cuadran con el Kelly/Monte Carlo actual ni son necesarios para cumplir las reglas.
