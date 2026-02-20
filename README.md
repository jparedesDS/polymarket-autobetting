# Poly-Autobetting

Bot de trading automático para mercados de predicción BTC en Polymarket. Opera en mercados UP/DOWN de 15 y 5 minutos con estrategia de compra a 45c, bail-out y auto-redeem.

---

## Estrategia

- **Compras:** Órdenes límite a 45c en UP y DOWN de cada mercado
- **Bail-out:** Si un lado supera 72c y el otro no se ha llenado → vender el lado perdedor
- **Auto-redeem:** Redimir posiciones ganadoras vía relayer gasless (sin gas)
- **Configuración:** Presupuesto, reserva y límite de exposición por mercado

---

## Requisitos

- Python 3.10+
- Cuenta en Polymarket con wallet (MetaMask EOA)
- USDC.e en Polygon y **depositado en Polymarket** (polymarket.com → Balance/Funds → Deposit). Si no depositas, el bot falla con `not enough balance / allowance`.

---

## Instalación

```powershell
cd poly-autobetting
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

---

## Configuración

1. Copia el archivo de ejemplo:
   ```powershell
   copy .env.example .env
   ```

2. Edita `.env` con:
   - `POLYMARKET_PRIVATE_KEY` — Clave privada de tu wallet (MetaMask)
   - `POLYMARKET_BUILDER_API_KEY` / `POLYMARKET_BUILDER_SECRET` / `POLYMARKET_BUILDER_PASSPHRASE` — Para auto-redeem gasless (opcional)

3. **Deposita USDC en Polymarket** (primera vez): polymarket.com → conectar wallet → Balance/Funds → Deposit. Sin esto el CLOB rechaza órdenes con `not enough balance / allowance`.

---

## Ejecución

### Mercados BTC 15 minutos
```powershell
.\venv\Scripts\Activate.ps1
python scripts/place_45.py
```

### Mercados BTC 5 minutos
```powershell
.\venv\Scripts\Activate.ps1
python scripts/place_45_5m.py
```

### Copy-trader (un solo proceso: copia + redeem)
```powershell
python scripts/copy_trader.py
```
Requiere en `.env`: `COPY_TRADER_USER_ADDRESSES` (direcciones a copiar, coma), `COPY_TRADER_PROXY_WALLET` (nuestra wallet). Opcional: `COPY_TRADER_COPY_SIZE_USD`, `COPY_TRADER_REDEEM_INTERVAL_SECONDS`. Sell y redeem usan la misma lógica que place_45 (mejor bid, relayer gasless).

### Redeem manual (sin interrumpir place_45 / copy_trader)
```powershell
python scripts/redeem_manual.py
```
Ejecuta una pasada de redeems gasless con tus posiciones cerradas/redeemables y termina. Mismas credenciales Builder que el resto.

**Si el relayer falla varias veces (429, límite diario):** para retirar a tu cartera pagando gas en POL:
```powershell
python scripts/redeem_manual_onchain.py --all
```
Ver [docs/REDEEM_RELAYER.md](docs/REDEEM_RELAYER.md#si-el-redeem-falla-varias-veces-retirar-on-chain).

### Bot de Telegram (dashboard y control)
```powershell
python scripts/telegram_bot.py
```
O con auto-reinicio si se cae: `python scripts/run_telegram_bot_loop.py`  
O todo en uno (place_45 + copy_trader + telegram): `python scripts/run_all.py`

Bot con **Summary**, **Pos**, **Bots** (place_45/copy_trader: Restart, Pause/Resume, Parameters) y **Redeem all**. Tras Redeem o Restart/Pause/Resume vuelve a Summary con mensaje ✅/❌. Requiere `TELEGRAM_BOT_TOKEN` en `.env`.  
**Documentación:** [docs/TELEGRAM_BOT.md](docs/TELEGRAM_BOT.md) (BotFather, scripts, botones, alertas). [TELEGRAM_CHECKLIST.md](TELEGRAM_CHECKLIST.md) (checklist rápido).

### Scripts auxiliares
```powershell
python scripts/verify_polymarket.py   # Verificar conexión API, órdenes, trades
python scripts/report_ganancias.py    # Reporte de P&L estimado desde trades CLOB
```

---

## Salida en consola — Colores

| Color | Uso |
|-------|-----|
| Verde | Compras (órdenes BUY colocadas) |
| Rojo | Ventas (bail-out, SELL) |
| Cyan | Redeems (posiciones canjeadas) |
| Magenta | Alertas, precio recibido en ventas, bail-out |
| Amarillo | Saldo USDC, avisos |
| Azul | Info general, mercados, resumen |

---

## Estructura del proyecto

```
poly-autobetting/
├── scripts/
│   ├── place_45.py        # Bot mercados 15 min
│   ├── place_45_5m.py     # Bot mercados 5 min
│   ├── copy_trader.py     # Copy-trading + redeem (un proceso)
│   ├── telegram_bot.py    # Bot Telegram: dashboard, posiciones, parámetros
│   ├── run_all.py        # place_45 + copy_trader + telegram (Reiniciar funciona)
│   ├── verify_polymarket.py
│   └── report_ganancias.py
├── src/bot/
│   ├── colores.py         # Paleta de colores para consola
│   └── ws_book_feed.py    # WebSocket precios en tiempo real
├── logs/                  # Logs diarios (bot_YYYYMMDD.log, telegram_bot.log)
├── .env                   # Credenciales (no subir a git)
├── TELEGRAM_CHECKLIST.md  # Checklist bot Telegram
└── requirements.txt
```

---

## Configuración económica (place_45.py)

| Parámetro | Valor | Descripción |
|-----------|-------|-------------|
| TOTAL_BUDGET | $70 | Presupuesto total |
| RESERVE_PCT | 20% | Reserva no utilizada |
| MAX_MARKETS_EXPOSURE | 2 | Máx. mercados con órdenes vivas |
| PRICE | 0.45 | Precio de compra UP/DOWN |
| BAIL_PRICE | 0.72 | Umbral para bail-out |

---

## Logs

- **Consola:** INFO, con colores
- **Archivo:** `logs/bot_YYYYMMDD.log` (DEBUG)
- **Resumen:** Cada 60 segundos (órdenes, redeems, PnL estimado)

---

## Redeem gasless (relayer)

Si ves **429** o "Not possible yet, will retry" al redimir: no es fallo del programa; es el **límite del relayer** de Polymarket (25 peticiones/minuto y cupo diario según tu tier de Builder). La implementación sigue la [documentación oficial](https://docs.polymarket.com/developers/builders/relayer-client). Detalle en **[docs/REDEEM_RELAYER.md](docs/REDEEM_RELAYER.md)**. **Cómo evitar 429 (variables y buenas prácticas):** **[docs/EVITAR_429_RELAYER.md](docs/EVITAR_429_RELAYER.md)**.

---

## Aviso

Este software es con fines educativos. Operar en mercados de predicción implica riesgo. Úsalo bajo tu responsabilidad.
