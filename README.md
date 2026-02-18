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
- USDC.e en Polygon para operar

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
│   ├── verify_polymarket.py
│   └── report_ganancias.py
├── src/bot/
│   ├── colores.py         # Paleta de colores para consola
│   └── ws_book_feed.py    # WebSocket precios en tiempo real
├── logs/                  # Logs diarios (bot_YYYYMMDD.log)
├── .env                   # Credenciales (no subir a git)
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

## Aviso

Este software es con fines educativos. Operar en mercados de predicción implica riesgo. Úsalo bajo tu responsabilidad.
