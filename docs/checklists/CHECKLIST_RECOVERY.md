# Checklist de recuperación — poly-autobetting

Úsalo cuando el bot crashea, se cae internet, o arrancas de nuevo.
Sigue los pasos en orden.

---

## ① Antes de arrancar por primera vez (o tras cambiar wallet)

- [ ] Rellenar `.env` con todas las variables (ver `.env.example`)
- [ ] Ejecutar **una sola vez** por wallet:
  ```
  python scripts/approve_allowance.py
  ```
  Aprueba dos cosas:
  - USDC.e → Exchange (necesario para COMPRAR)
  - CTF.setApprovalForAll → Exchange (necesario para VENDER / bail-out)

  > ⚠ Sin esto, el bail-out falla con `not enough balance / allowance`.

- [ ] Verificar que tienes POL suficiente para gas (`≥ 0.002 POL`)
- [ ] Verificar que tienes USDC.e en Polymarket (>= `TOTAL_BUDGET` en `.env`)

---

## ② El bot se cayó / crasheó

### A) Revisar logs para entender qué pasó
```
# Ver últimas líneas del log de hoy
logs/bot_20260218.log          ← place_45
logs/bot_5m_20260218.log       ← place_45_5m  (si existe)
logs/copy_trader_20260218.log  ← copy_trader
```

### B) Comprobar posiciones abiertas antes de reiniciar
- Entra en [polymarket.com](https://polymarket.com) → Portfolio
- Hay órdenes vivas o posiciones sin redimir?
- Si hay posiciones que ya cerraron → el bot las redimirá automáticamente al arrancar (scan inicial)

### C) Comprobar archivos de estado
```
# Si el bot se cerró mal, puede existir un .pid residual; no es problema, se sobreescribe
data/place_45.pid
data/copy_trader.pid

# Archivos de pausa (el bot no operará si existen)
data/pause_place_45.txt
data/pause_copy_trader.txt
# → Borrar si no quieres que esté pausado
```

### D) Reiniciar normalmente
```
python scripts/place_45.py
python scripts/place_45_5m.py
python scripts/copy_trader.py
```

---

## ③ Se cayó internet durante una operación activa

| Escenario | Qué hace el bot al volver |
|-----------|--------------------------|
| Orden abierta pero sin llenar | El bot la detecta al arrancar y no duplica |
| Posición llenada, mercado abierto | Continúa vigilando precio y bail-out |
| Posición llenada, mercado cerrado | Scan inicial detecta mercados cerrados y redime |
| Bail-out a medias (venta enviada, no confirmada) | Si la orden no se llenó, expira en 5 min; el bot vuelve a intentar bail si el precio sigue alto |

**Clave:** el bot hace `Scanning recent markets for redemption...` en cada arranque → recupera posiciones sin redimir automáticamente.

---

## ④ La venta (bail-out) falla con "not enough balance / allowance"

**Causa:** no has ejecutado `approve_allowance.py` para CTF.

**Solución:**
```
python scripts/approve_allowance.py
```
Solo hace falta **una vez** por wallet. El bot te avisa al arrancar si no está aprobado:
```
⚠ CTF allowance NO configurado — bail-out/SELL fallarán con 'not enough allowance'.
  Solución: python scripts/approve_allowance.py
```

---

## ⑤ El bot no coloca órdenes (pero arranca bien)

Verificar en orden:
- [ ] El mercado actual existe (`btc-updown-15m-TIMESTAMP` o `btc-updown-5m-TIMESTAMP`)
- [ ] `clob_bal >= BUDGET_PER_MARKET + MIN_WALLET_RESERVE` — si no, depositar más USDC.e
- [ ] `MAX_MARKETS_EXPOSURE` no superado — si hay 2 mercados activos y el límite es 2, espera a que resuelvan
- [ ] El bot no está pausado: comprobar que no existe `data/pause_place_45.txt`
- [ ] Allowance USDC >= `BUDGET_PER_MARKET` (ver línea `Allowance: $X` al arrancar)

---

## ⑥ El redeem falla (429 — rate limit relayer)

- El relayer tiene límite de ~25 tx/min y ~100 tx/día
- El bot automáticamente cambia a **on-chain** durante 1 hora si recibe 429
- Variables para controlar:
  - `RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS=3` (añadir en `.env`)
  - `PLACE_45_MAX_REDEEMS_PER_RUN=5`
  - `COPY_TRADER_MAX_REDEEMS_PER_RUN=5`

---

## ⑦ Estado actual de la estrategia (place_45)

Basado en el análisis del paper de Becker (400M trades Polymarket):

| Parámetro | Valor actual | Por qué |
|-----------|-------------|---------|
| Precio entrada | 0.45 | Zona mid-range (maker structural edge +2.66%) |
| BAIL_PRICE | 0.72 | Salida cuando un lado > 72% (evitar pérdida total) |
| UP + DOWN simultáneo | ✓ | Cubrimos ambos lados; ganamos el lado ganador |
| Limit orders (MAKER) | ✓ | Makers ganan +0.77–1.25% vs takers en media |
| MAX_MARKETS_EXPOSURE | 2 | Kelly empírico: no sobreexponer, distribución de outcomes |

**Punto clave del paper:** los takers pierden en 80/99 niveles de precio.
Nuestro bot es **maker** (pone órdenes a 0.45 y espera llenado) → structural edge.

---

## ⑧ Checklist rápido antes de cada sesión

```
[ ] .env tiene POLYMARKET_PRIVATE_KEY y builder creds
[ ] approve_allowance.py ejecutado (✓ USDC + ✓ CTF)
[ ] Balance USDC.e en Polymarket >= TOTAL_BUDGET
[ ] POL en MetaMask >= 0.01 (para redeems on-chain si relayer falla)
[ ] No hay archivos data/pause_*.txt
[ ] Telegram bot corriendo (opcional pero recomendado)
[ ] logs/ tiene espacio libre
```

---

## Archivos clave del proyecto

```
.env                        ← configuración privada (no subir a git)
.env.example                ← plantilla con todas las variables
scripts/place_45.py         ← bot BTC 15min UP/DOWN
scripts/place_45_5m.py      ← bot BTC 5min UP/DOWN
scripts/copy_trader.py      ← bot copia trades de otro trader
scripts/approve_allowance.py← aprueba USDC + CTF (¡ejecutar una vez!)
scripts/telegram_bot.py     ← panel de control por Telegram
scripts/ver_ganancias.py    ← ver historial de P&L
logs/                       ← logs diarios de cada bot
data/                       ← archivos de estado (PIDs, pausa, ganancias)
```
