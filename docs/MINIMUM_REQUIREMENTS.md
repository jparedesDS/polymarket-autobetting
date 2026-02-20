# Mínimos recomendados (wallet)

Todo en **USDC.e** (Polymarket usa USDC.e, no USDC nativo). En MetaMask debes tener USDC.e en Polygon.

| Concepto | Mínimo | Recomendado | Notas |
|----------|--------|-------------|--------|
| **USDC.e en MetaMask** (Polygon) | — | Lo que vayas a depositar | Solo para depositar en Polymarket. |
| **Balance CLOB** (en Polymarket) | **$15** (reserva mínima) | **$27+** (place_45: reserva + 1 mercado) / **$15+** (copy_trader) | El bot no opera por debajo de **$15** en wallet (reserva fija). |
| **Allowance CLOB** | **$5** | Igual que balance | Aprobación en polymarket.com (Settings → Approve). |
| **POL** (Polygon) | **~0.01** | 0.1 | Redeem es gasless; POL solo por si acaso. |

## place_45

- **Mínimo** para que no falle por saldo: **$5** balance + **$5** allowance en Polymarket.
- **Recomendado** para 1 mercado: **$30** (BUDGET_PER_MARKET).
- **Recomendado** para usar el bot bien: **$56–70** (USABLE_BUDGET / TOTAL_BUDGET).

Si al arrancar ves *"Your wallet may be insufficient"*, deposita más USDC.e en Polymarket (Balance → Deposit) y aprueba (Settings → Approve).

## copy_trader

- **Mínimo** para una copia: ~**$10–15** (COPY_SIZE_USD × PCT/100, con tope COPY_MAX_USD_PER_MARKET).
- Misma wallet/CLOB que place_45; si place_45 tiene suficiente, copy_trader también.

## Verificar allowance al arranque (sin coste)

- **place_45** y **copy_trader** comprueban balance y allowance al iniciar (llamada API de solo lectura).
- No gastas nada; solo ves en log si tienes suficiente ($5 balance + $5 allowance mínimo).
- Si falta allowance, el log sugiere: `python scripts/approve_allowance.py`.

## ¿Firma (approve) cada vez que abro el programa?

- **No hace falta** y **tiene coste**: cada approve es una **transacción on-chain** (gas en POL).
- El approve suele ser **ilimitado** (una vez aprobado, no hay que repetirlo).
- **Recomendado**: verificar al arranque (ya lo hacen los bots, sin coste) y ejecutar `approve_allowance.py` **solo cuando** allowance sea 0 o bajo (una vez, gasta un poco de POL).

## ¿Mi wallet sirve?

- **place_45**: al arrancar muestra `Balance for orders (CLOB): $X | Allowance: $Y` y dice "Wallet OK" o "may be insufficient".
- **copy_trader**: igual, muestra `Balance (CLOB): $X | Allowance: $Y` al arrancar.
- **Telegram → Summary**: ves USDC.e (MetaMask) y, si hay CLOB, el saldo ahí.
- Si tienes **$3.12** en MetaMask pero **$0** en Polymarket (Balance/Allowance), los bots no pueden colocar órdenes: hay que **depositar USDC.e** en polymarket.com (Balance → Deposit) y **aprobar** (Settings → Approve o `python scripts/approve_allowance.py`).
