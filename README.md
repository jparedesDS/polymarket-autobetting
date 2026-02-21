# Poly-Autobetting

Bot de trading automático para mercados de predicción BTC en Polymarket. Opera en mercados **UP/DOWN de 15 y 5 minutos** con estrategia maker a 45c, bail-out multicapa y auto-redeem gasless.

**Modo recomendado:** un solo bot (**5m**, `place_45_5m.py`) con todo el bankroll: mejor fill rate, ROI de sesión en consola y Telegram, alertas de errores y ganancias por Telegram.

---

## Índice

1. [Estrategia](#estrategia)
2. [Arquitectura de feeds en tiempo real](#arquitectura-de-feeds-en-tiempo-real)
3. [Kelly Criterion & calibración](#kelly-criterion--calibración)
4. [Bail-out multicapa](#bail-out-multicapa)
5. [Requisitos e instalación](#requisitos-e-instalación)
6. [Configuración (.env)](#configuración-env)
7. [Ejecución](#ejecución)
8. [Bot Telegram — menús, ROI sesión y alertas](#bot-telegram--menús-roi-sesión-y-alertas)
9. [Rendimiento y optimizaciones (5m)](#rendimiento-y-optimizaciones-5m)
10. [Backtesting y recalibración](#backtesting-y-recalibración)
11. [Estructura del proyecto](#estructura-del-proyecto)
12. [Logs y métricas](#logs-y-métricas)
13. [Redeem gasless y fallback on-chain](#redeem-gasless-y-fallback-on-chain)
14. [Configuración completa (.env)](#configuración-completa-env)

---

## Estrategia

El bot opera en dos tipos de mercado de Polymarket:

| Bot | Mercado | Intervalo | Slug |
|-----|---------|-----------|------|
| `place_45.py` | BTC UP/DOWN 15 min | 900 s | `btc-updown-15m-{ts}` |
| `place_45_5m.py` | BTC UP/DOWN 5 min | 300 s | `btc-updown-5m-{ts}` |

**Flujo por mercado:**

```
1. DESCUBRIR   Gamma API detecta el mercado 2-3 min antes del inicio
2. ENTRAR      2 órdenes limit BUY @ 0.45 (UP y DN) — somos MAKER
3. ESPERAR     Órdenes en el libro; se llenan cuando el precio toca 0.45
4. BAIL-OUT    Si un lado sube >68c (5m) / >72c (15m) y el otro no llenó → vender (3 señales)
5. REDEEM      Mercado cerrado → relayer gasless devuelve USDC (≈+11% ROI)
```

**Rentabilidad por escenario:**

| Escenario | Probabilidad | ROI neto (maker, fees incluidas) |
|-----------|-------------|----------------------------------|
| Ambas legs llenan → redeem | ~82–90% según volumen | **+11.1%** |
| Solo una llena → UP gana | ~5–9% | **+122%** |
| Solo una llena → DN gana | ~5–9% | **+122%** |
| Bail-out single-leg | cuando precio adverso >68c (5m) / >72c (15m) | **~-32% (5m)** / ~-38% (15m) (sin bail: -100%) |

> La clave de la estrategia: el mercado debe tocar 0.45 en ambas direcciones durante el intervalo. Los mercados BTC 15m/5m tienen suficiente volatilidad para que esto ocurra en el ~82–90% de los casos en volumen alto.

**¿Cómo se generan las apuestas UP y DN?** El bot **siempre apuesta a los dos lados** (UP y DOWN) a 0.45, con 50% del presupuesto por lado; el tamaño lo da Kelly. Detalle: [docs/COMO_FUNCIONAN_APUESTAS_UP_DN_5M.md](docs/COMO_FUNCIONAN_APUESTAS_UP_DN_5M.md).

---

## Arquitectura de feeds en tiempo real

El bot usa **tres fuentes simultáneas** para obtener precios, de menor a mayor latencia frente a la realidad del mercado:

```
┌─────────────────────────────────────────────────────────────────┐
│  RTDS Binance/Chainlink   wss://ws-live-data.polymarket.com     │
│  BTC/USD spot + oráculo Chainlink → señal más adelantada        │
│  Latencia real: ~100-500 ms (Binance); ~1-5 s (Chainlink)       │
├─────────────────────────────────────────────────────────────────┤
│  CLOB best_bid_ask push   wss://ws-subscriptions-clob.poly...   │
│  Push directo del mejor bid/ask sin reconstruir el libro        │
│  Activado con custom_feature_enabled=true                       │
│  Latencia: ~200 ms–1 s (precio del token de Polymarket)         │
├─────────────────────────────────────────────────────────────────┤
│  CLOB book snapshot       mismo endpoint                        │
│  Reconstrucción incremental del libro (price_change delta)      │
│  Válido 15 s (IDLE_TIMEOUT_S); fallback si best_bid_ask pierde  │
└─────────────────────────────────────────────────────────────────┘
```

**Por qué tres fuentes:** cuando BTC se mueve bruscamente, el libro de órdenes de Polymarket tarda segundos en repreciarse. Con el precio BTC real (RTDS), el bail-out se dispara antes de que el libro lo refleje.

Ver documentación completa: [docs/APIS_Y_FEEDS.md](docs/APIS_Y_FEEDS.md)

---

## Kelly Criterion & calibración

El bot usa **Kelly Criterion empírico** para dimensionar cada posición en función del bankroll disponible (USDC.e en MetaMask).

```
BUDGET_PER_MARKET = bankroll × KELLY_FRACTION
```

La fracción de Kelly óptima se determina con **Monte Carlo bootstrap** sobre mercados BTC 15m históricos, incluyendo fees reales y el mecanismo bail-out.

### Resultado de calibración (febrero 2026, 395 mercados, 30 días)

| Métrica | Valor |
|---------|-------|
| Volumen mediano por mercado | $156K → fill rate ~90% |
| E[ROI] por trade | +13.25% |
| CV_edge (std/mean) | 1.81 |
| Kelly max-growth | 30% |
| Kelly max-safe (P95 DD < 20%) | 17% |
| **Kelly recomendado (configurado)** | **13%** |
| P95 drawdown @ 13% | 15.1% |
| Con 2 mercados máx → exposición total | 2 × 13% = 26% del bankroll |

Para 5m (menor volumen, menor fill rate):

| | 5m |
|--|--|
| Kelly recomendado | 7% |
| Exposición máx (3 mercados) | 21% |

Ver documentación completa: [docs/KELLY_CALIBRACION.md](docs/KELLY_CALIBRACION.md)

---

## Bail-out multicapa

Cuando solo una leg se llena y el mercado se mueve en contra, el bot vende la posición para limitar la pérdida. Hay **tres señales de bail** que se comprueban en cada ciclo:

### Señal 1 — BAIL-BTC (más adelantada)
Fuente: RTDS Binance/Chainlink (`wss://ws-live-data.polymarket.com`)

```
Si BTC se movió ≥ BAIL_BTC_PCT% contra la posición desde la apertura
→ [BAIL-BTC] Sell inmediato
```

Ventaja: se dispara **antes** de que el libro CLOB reprecie los tokens. El precio de recuperación es mayor porque la leg perdedora aún vale ~0.20–0.25 en el mercado.

### Señal 2 — BAIL-OUT (libro CLOB)
Fuente: `best_bid_ask` push del CLOB WebSocket

```
Si ask del lado ganador ≥ BAIL_PRICE (5m: 0.68, 15m: 0.72)
  y el otro lado tiene balance = 0
→ [BAIL-OUT] Sell al mejor bid
```

Con `custom_feature_enabled=true`, el precio llega por push directo (sin recalcular el libro entero). La caché `_best_ask` no expira — el bail nunca se pierde por `IDLE_TIMEOUT`.

### Señal 3 — market_resolved (trigger de redeem)
Fuente: evento `market_resolved` del CLOB WebSocket

```
Mercado cerrado (Chainlink oracle) → redeem inmediato
```

Antes: el bot esperaba el intervalo de redeem (60 s). Ahora: redeem en el próximo ciclo (~5 s).

### Configuración bail-out en `.env`

5m (`place_45_5m.py`) usa por defecto **BAIL_PRICE=0.68** (calibrado con Monte Carlo + dataset 5m). 15m usa 0.72. Ver [Calibración 5m](docs/CALIBRACION_5M.md).

```env
PLACE_45_5M_BAIL_PRICE=0.68       # 5m: umbral libro CLOB (señal 2)
PLACE_45_BAIL_PRICE=0.72         # 15m: umbral libro CLOB
PLACE_45_5M_BAIL_BTC_PCT=0.35     # 5m: umbral % movimiento BTC (señal 1)
PLACE_45_BAIL_BTC_PCT=0.5        # 15m
PLACE_45_MIN_BAIL_BID=0.04        # advertencia de bail tardío (bid < 4c)
```

---

## Requisitos e instalación

```
Python 3.10+
Cuenta Polymarket con wallet MetaMask (EOA)
USDC.e en Polygon depositado en Polymarket
```

```powershell
cd poly-autobetting
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Primera vez — depositar en Polymarket:**
polymarket.com → conectar wallet → Balance/Funds → Deposit.
Sin depósito el CLOB rechaza órdenes con `not enough balance / allowance`.

**Primera vez — aprobar allowance CTF** (necesario para bail-out/sell):
```powershell
python scripts/approve_allowance.py
```

---

## Configuración (.env)

```powershell
copy .env.example .env
```

Variables obligatorias:

| Variable | Descripción |
|----------|-------------|
| `POLYMARKET_PRIVATE_KEY` | Clave privada wallet (MetaMask) |
| `POLYMARKET_BUILDER_API_KEY` | Para redeem gasless (Builder relayer) |
| `POLYMARKET_BUILDER_SECRET` | ídem |
| `POLYMARKET_BUILDER_PASSPHRASE` | ídem |
| `TELEGRAM_BOT_TOKEN` | Si usas el bot de Telegram |

Ver [Configuración completa (.env)](#configuración-completa-env) para todas las variables.

---

## Ejecución

### Mercados BTC 15 minutos
```powershell
.\venv\Scripts\Activate.ps1
python scripts/place_45.py
```

### Mercados BTC 5 minutos
```powershell
python scripts/place_45_5m.py
```

### Copy-trader
```powershell
python scripts/copy_trader.py
```
Requiere en `.env`: `COPY_TRADER_USER_ADDRESSES`, `COPY_TRADER_PROXY_WALLET`.

### Bot de Telegram
```powershell
python scripts/telegram_bot.py
# o con auto-reinicio:
python scripts/run_telegram_bot_loop.py
```

### Todo en uno (place_45 + copy_trader + telegram)
```powershell
python scripts/run_all.py
```

### Redeem manual (sin interrumpir el bot)
```powershell
python scripts/redeem_manual.py
```

### Redeem on-chain (fallback si el relayer falla)
```powershell
python scripts/redeem_manual_onchain.py --all
```
Ver [docs/REDEEM_RELAYER.md](docs/REDEEM_RELAYER.md)

### Backtesting Kelly
Ver [Calibración 5m](docs/CALIBRACION_5M.md), [Backtest 5m (profit y Kelly)](docs/BACKTEST_5M.md) y [Drawdown y cambios Polymarket](docs/DRAWDOWN_Y_CAMBIOS_POLYMARKET.md).

```powershell
# Calibración mensual (30 días, 10K simulaciones) — 15m
python scripts/backtest_kelly.py --days 30 --sims 10000 --kelly 0.13 --bail-price 0.72

# Backtest 5m (fill proxy 74%, profit y Kelly) — ver docs/BACKTEST_5M.md
python scripts/backtest_kelly.py --interval 5m --days 60 --fill-both 0.74 --bail-price 0.68 --sims 10000

# Dataset 5m para recalibrar BAIL_BTC_PCT / BAIL_PRICE
python scripts/download_dataset.py --days 60 --interval 5m

# Tras cambio en Polymarket
python scripts/backtest_kelly.py --days 14

# Tras racha mala (>3 bails)
python scripts/backtest_kelly.py --days 7

# Modo taker (copy_trader)
python scripts/backtest_kelly.py --mode taker --days 30
```

### Scripts auxiliares
```powershell
python scripts/verify_polymarket.py    # Verificar conexión API, órdenes, trades
python scripts/report_ganancias.py     # Reporte P&L estimado desde trades CLOB
```

---

## Bot Telegram — menús, ROI sesión y alertas

El bot de Telegram ofrece un dashboard completo con los siguientes menús:

| Botón | Función |
|-------|---------|
| **Summary** | Dashboard: balance (USDC.e, **CLOB**, posiciones, POL), **ROI de sesión** (desde arranque del bot), ROI 24h y desde baseline |
| **Pos** | Posiciones por mercado con hora (ej. `1:45PM–2:00PM`) y badge `·15m`/`·5m` |
| **Bots** | Control de place_45/place_45_5m/copy_trader: Restart, Pause/Resume, Parameters |
| **Redeem all** | Forzar redeem inmediato de todas las posiciones redeemables |
| **⚙️ Calibration** | Guía de recalibración + acciones de backtest |

### ROI de sesión

- **Consola:** el bot muestra en cada ciclo el ROI desde el balance CLOB al arrancar (`▲+X.X%` y `+$Y.YY` estimado de redeems).
- **Telegram:** en Summary aparece la línea *Esta sesión* con P&L y % desde el inicio. Si el bot escribe `data/session_5m.json`, Telegram usa esos datos; si no, rastrea el PID del bot y guarda el balance CLOB al detectar reinicio (`data/tg_session_5m.json`).

### Alertas push (errores y ganancias)

Si defines **`TELEGRAM_ALLOWED_CHAT_IDS`** en `.env` (uno o más IDs separados por coma), recibes en ese chat:

| Tipo | Formato | Cuándo |
|------|---------|--------|
| **Error** | `🚨 ERROR [5m]` + mensaje | Bail-out fallido, redeem on-chain fallido, errores graves |
| **Crítico** | `🚨🚨 CRÍTICO [5m]` + mensaje | Stop-loss de sesión, etc. |
| **Ganancia** | `💰 ✅ Redeem +$X.XX \| Sesión: +$Y.YY (ROI +Z.Z%)` | Cada redeem exitoso (relayer u on-chain) |

Las alertas se leen de `data/bot_alerts.jsonl` cada 15 s. Sin `TELEGRAM_ALLOWED_CHAT_IDS` no se envía ninguna alerta push.

### Menú Calibración

Muestra los valores actuales de Kelly, bail-price y fill rate del modelo. Botones:

- **Fill Stats (log)** — Lee el log del bot y muestra fill stats recientes (mercados entrados, pares completos, single-leg, bail-outs, p_fill real vs modelo)
- **Backtest 30d / 14d / 7d** — Ejecuta `backtest_kelly.py` con los días indicados

---

## Rendimiento y optimizaciones (5m)

Orientado a **un solo bot 5m** en ejecución:

- **Cachés TTL:** `get_orders` 3 s (evita decenas de llamadas por ciclo), `check_token_balance` 6 s. Balance CLOB 8 s.
- **Pre-suscripción WS:** mercados que abren en >2 min solo suscriben tokens al WebSocket y no hacen checks de API hasta que se acercan (menos carga y depth listo al abrir).
- **Limpieza WebSocket:** cada ~20 s se llama `cleanup_tokens()` con los tokens de mercados activos para evitar acumulación de memoria (antes: >700 tokens tras 12 h).
- **Gamma API:** un reintento automático en timeout o 5xx antes de dar el mercado por no disponible.
- **Kelly desde CLOB:** al arranque y tras cada pasada de redeem exitosa se recalcula el presupuesto por mercado desde el balance CLOB (no MetaMask). Cap opcional por mercado: `PLACE_45_5M_MAX_BUDGET_PER_MARKET` (0 = sin cap).
- **Redeem on-chain:** nonce se obtiene y firma de nuevo en cada intento de RPC para evitar "nonce too low". Tras N fallos del relayer (p. ej. 429), paso a on-chain con cooldown configurable (p. ej. 12 h).
- **Evitar carreras:** `get_orders` y `get_collateral_balance_allowance` se ejecutan en secuencia para no compartir el mismo cliente SDK en paralelo (evita "deque mutated during iteration").

---

## Backtesting y recalibración

### ¿Cuándo recalibrar?

| Cuándo | Acción |
|--------|--------|
| Cada semana (30 s) | Leer volumen mediano en el log del bot |
| Cada mes | `backtest_kelly.py --days 30` |
| Tras cambio en Polymarket (fees, mecánica) | `backtest_kelly.py --days 14` |
| Tras racha mala (>3 bails seguidos) | `backtest_kelly.py --days 7` |

### Cómo interpretar los resultados

```
Kelly safe (P95<20%): 0.17    ← máximo con P95 drawdown < 20%
Kelly growth max:     0.30    ← máximo crecimiento esperado (arriesgado)
P95 drawdown @ 0.13:  15.1%  ← con Kelly 13%, el peor 5% de escenarios tiene -15%
E[ROI] / trade:       +13.2% ← retorno esperado por mercado
```

**Regla general:** usar el `Kelly safe`, nunca el `Kelly growth`. El recomendado (0.13) está por debajo del safe (0.17) para mayor margen de seguridad.

Ver documentación técnica completa: [docs/KELLY_CALIBRACION.md](docs/KELLY_CALIBRACION.md)

---

## Estructura del proyecto

```
poly-autobetting/
├── scripts/
│   ├── place_45.py            # Bot mercados BTC 15 min (estrategia maker)
│   ├── place_45_5m.py         # Bot mercados BTC 5 min
│   ├── copy_trader.py         # Copy-trading + redeem (taker)
│   ├── backtest_kelly.py      # Monte Carlo: calibración Kelly con fees reales
│   ├── telegram_bot.py        # Dashboard Telegram + menú Calibración
│   ├── run_all.py             # place_45 + copy_trader + telegram
│   ├── run_telegram_bot_loop.py
│   ├── redeem_manual.py       # Redeem gasless manual (sin interrumpir bot)
│   ├── redeem_manual_onchain.py   # Redeem on-chain (fallback, paga gas POL)
│   ├── approve_allowance.py   # Aprobar CTF allowance (necesario para sell/bail)
│   ├── verify_polymarket.py   # Verificar conexión API
│   └── report_ganancias.py    # Reporte P&L
├── src/bot/
│   ├── ws_book_feed.py        # CLOB WebSocket: book + best_bid_ask + market_resolved
│   ├── ws_btc_price_feed.py   # RTDS WebSocket: precio BTC Binance + Chainlink
│   ├── dashboard.py           # Dashboard consola (Rich live)
│   └── colores.py             # Paleta de colores ANSI
├── docs/
│   ├── KELLY_CALIBRACION.md   # Kelly Criterion, Monte Carlo, fees, calibración
│   ├── CALIBRACION_5M.md           # 0.68, pérdidas en bails, dataset, Polymarket
│   ├── DRAWDOWN_Y_CAMBIOS_POLYMARKET.md  # Por qué drawdowns; taker fees 5m feb 2026
│   ├── APIS_Y_FEEDS.md        # Polymarket CLOB, RTDS, Gamma API — referencia completa
│   ├── REDEEM_RELAYER.md      # Relayer gasless: endpoints, errores, fallback
│   ├── EVITAR_429_RELAYER.md  # Rate limits del relayer y buenas prácticas
│   ├── MERCADOS_BTC_Y_LATENCIA.md  # Estructura de mercados BTC, latencia
│   ├── TELEGRAM_BOT.md        # Configuración y uso del bot Telegram
│   └── MINIMUM_REQUIREMENTS.md
├── data/                      # session_5m.json (bot), tg_session_5m.json (Telegram), bot_alerts.jsonl (alertas)
├── logs/                      # Logs diarios (bot_YYYYMMDD.log, telegram_bot.log)
├── .env                       # Credenciales y configuración (no subir a git)
├── .env.example               # Plantilla
└── requirements.txt
```

---

## Logs y métricas

### Consola — colores

| Color | Significado |
|-------|-------------|
| Verde | Órdenes BUY colocadas |
| Rojo | Ventas bail-out (SELL) |
| Cyan | Redeems (gasless o on-chain) |
| Magenta | Alertas, precio de venta, bail tardío |
| Amarillo | Saldo USDC, avisos |
| Azul | Info general, resumen |

### Resumen de sesión (cada N ciclos)

El bot imprime automáticamente un resumen con:
- **ROI de sesión:** P&L y % desde el balance CLOB al arrancar (*Esta sesión*), no desde un baseline histórico.
- Órdenes colocadas, órdenes fallidas, `markets_entered`, `pairs_both_filled`, `pairs_one_filled`, `bail_outs`
- `p_fill_real` — fill rate real de la sesión
- Est. redeems — ganancia estimada acumulada de redeems

### Señales de diagnóstico importantes

| Log | Significado | Acción |
|-----|-------------|--------|
| `[BAIL-BTC]` | Señal RTDS BTC price | Normal si BTC se movió rápido |
| `[BAIL-OUT]` | Señal libro CLOB | Normal |
| `[BAIL-OUT TARDÍO]` | Ask > 0.90 al disparar bail | Feed WS podría ir lento |
| `[BAIL TARDÍO]` | Bid < MIN_BAIL_BID al vender | Mercado ya resuelto, recuperación mínima |
| `[ONE-SIDE]` | Solo una orden colocada | Riesgo de posición one-sided |
| `[WS] market_resolved` | Mercado cerrado por WS push | Redeem inmediato |
| `[BTC-FEED] Precio apertura` | BTC price capturado al entrar | Feed RTDS operativo |

---

## Redeem gasless y fallback on-chain

El bot redime posiciones ganadoras vía el **Builder Relayer** de Polymarket (sin gas).

- **Límites:** 25 req/min y cuota diaria (p. ej. 100 tx/día en cuentas Unverified)
- **Timeout:** 60 s por transacción (el relayer confirma en blockchain)
- **Anti-duplicados:** si una tx está pendiente se guarda `pending_tx_id` y solo se comprueba su estado
- **Fallback automático:** si el relayer devuelve 429 o tras **N fallos consecutivos** (`PLACE_45_5M_REDEEM_FAILURES_BEFORE_ONCHAIN=1`), el bot pasa a redeem **on-chain** (pagas gas POL). Tras activarse, un cooldown (`PLACE_45_5M_REDEEM_ONCHAIN_COOLDOWN_SECONDS=43200` = 12 h) evita volver al relayer hasta que la cuota se renueve.
- **On-chain:** el script de redeem on-chain obtiene un **nonce nuevo por cada intento de RPC** y re-firma la tx, evitando el error "nonce too low" al probar varios nodos.

Ver [docs/REDEEM_RELAYER.md](docs/REDEEM_RELAYER.md) y [docs/EVITAR_429_RELAYER.md](docs/EVITAR_429_RELAYER.md).

---

## Configuración completa (.env)

```env
# ── Credenciales ──────────────────────────────────────────────────────
POLYMARKET_PRIVATE_KEY=<tu_clave_privada>
POLYMARKET_BUILDER_API_KEY=<builder_key>
POLYMARKET_BUILDER_SECRET=<builder_secret>
POLYMARKET_BUILDER_PASSPHRASE=<builder_passphrase>
TELEGRAM_BOT_TOKEN=<token_botfather>
TELEGRAM_CHAT_ID=<tu_chat_id>

# ── Kelly Criterion (place_45 15m) ────────────────────────────────────
PLACE_45_KELLY_ENABLED=true
PLACE_45_KELLY_FRACTION=0.13         # fracción bankroll por mercado
                                      # (backtest feb 2026, P95 DD=15.1%)

# ── Bail-out ─────────────────────────────────────────────────────────
PLACE_45_BAIL_PRICE=0.72             # señal CLOB: ask ganador > 72c
PLACE_45_BAIL_BTC_PCT=0.5            # señal RTDS: BTC ±0.5% desde apertura
PLACE_45_MIN_BAIL_BID=0.04           # advertencia bail tardío (bid < 4c)

# ── Fill rate modelo (para dashboard) ────────────────────────────────
PLACE_45_P_BOTH_FILL_MODEL=0.82      # referencia backtest (volumen medio)

# ── Kelly (place_45_5m, modo solo) ─────────────────────────────────────
PLACE_45_5M_KELLY_ENABLED=true
PLACE_45_5M_KELLY_FRACTION=0.09      # 4 mercados × 9% = 36% exposición máx
PLACE_45_5M_MAX_MARKETS=4            # mercados simultáneos 5m
PLACE_45_5M_MAX_BUDGET_PER_MARKET=0  # 0 = sin cap (Kelly libre); ej. 50 = máx $50/market
PLACE_45_5M_SESSION_STOP_LOSS_PCT=-18  # alerta si balance sesión cae >18%

# ── Velocidad y tiempos ───────────────────────────────────────────────
PLACE_45_LOOP_INTERVAL_SECONDS=0.25
PLACE_45_REDEEM_INTERVAL_SECONDS=60
PLACE_45_5M_LOOP_INTERVAL_SECONDS=0.25
PLACE_45_5M_REDEEM_INTERVAL_SECONDS=30

# ── Relayer y fallback on-chain ───────────────────────────────────────
RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS=3
PLACE_45_5M_REDEEM_FAILURES_BEFORE_ONCHAIN=1   # 1 fallo → on-chain (cuota 100 tx/día)
PLACE_45_5M_REDEEM_ONCHAIN_COOLDOWN_SECONDS=43200  # 12 h antes de probar relayer de nuevo

# ── Telegram alertas ─────────────────────────────────────────────────
TELEGRAM_ALLOWED_CHAT_IDS=123456789  # IDs de chat para recibir alertas (errores + ganancias)
```

---

## Aviso

Este software es con fines educativos. Operar en mercados de predicción implica riesgo de pérdida total del capital. Úsalo bajo tu responsabilidad.
