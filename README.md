<div align="center">

# 🎯 Poly-Autobetting

**Bot de trading automático para mercados de predicción BTC en Polymarket**

*Maker @ 45¢ · Bail-out multicapa · Redeem gasless · 15m & 5m*

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![Polymarket](https://img.shields.io/badge/Polymarket-Polygon-8B5CF6.svg)](https://polymarket.com)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

---

### 👤 Creador

**xht** — artículos y estrategias en la **comunidad Cryptobro** · **Twitter/X:** [@cryptobro](https://x.com/cryptobro)

*Si compartes o adaptas el proyecto, agradecemos crédito al autor y a la comunidad.*

---

</div>

## 📌 Resumen

Bot que opera en mercados **UP/DOWN de 15 y 5 minutos** en Polymarket: órdenes limit BUY a 0.45 (maker), bail-out multicapa con tres señales (RTDS BTC, libro CLOB, `market_resolved`) y auto-redeem gasless con fallback on-chain.

**Modo recomendado:** un solo bot (**5m**, `place_45_5m.py`) con todo el bankroll → mejor fill rate, ROI de sesión en consola y Telegram, alertas de errores y ganancias.

---

## 📑 Índice

| # | Sección |
|---|--------|
| 1 | [Estrategia](#-estrategia) |
| 2 | [Arquitectura de feeds](#-arquitectura-de-feeds-en-tiempo-real) |
| 3 | [Kelly Criterion & calibración](#-kelly-criterion--calibración) |
| 4 | [Bail-out multicapa](#-bail-out-multicapa) |
| 5 | [Requisitos e instalación](#-requisitos-e-instalación) |
| 6 | [Configuración (.env)](#-configuración-env) |
| 7 | [Ejecución](#-ejecución) |
| 8 | [Bot Telegram](#-bot-telegram--menús-roi-sesión-y-alertas) |
| 9 | [Rendimiento (5m)](#-rendimiento-y-optimizaciones-5m) |
| 10 | [Backtesting](#-backtesting-y-recalibración) |
| 11 | [Estructura del proyecto](#-estructura-del-proyecto) |
| 12 | [Logs y métricas](#-logs-y-métricas) |
| 13 | [Redeem gasless y on-chain](#-redeem-gasless-y-fallback-on-chain) |
| 14 | [Configuración completa (.env)](#-configuración-completa-env) |

---

## 🎲 Estrategia

El bot opera en dos tipos de mercado:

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

| Escenario | Probabilidad | ROI neto (maker, fees incl.) |
|-----------|-------------|------------------------------|
| Ambas legs llenan → redeem | ~82–90% | **+11.1%** |
| Solo una llena → UP gana | ~5–9% | **+122%** |
| Solo una llena → DN gana | ~5–9% | **+122%** |
| Bail-out single-leg | precio adverso >68c/72c | **~-32% (5m)** / ~-38% (15m) |

> La clave: el mercado debe tocar 0.45 en ambas direcciones durante el intervalo. Los mercados BTC 15m/5m tienen suficiente volatilidad para que esto ocurra en ~82–90% de los casos con volumen alto.

**Apuestas UP y DN:** el bot **apuesta a los dos lados** (UP y DOWN) a 0.45; el tamaño lo da Kelly. → [docs/COMO_FUNCIONAN_APUESTAS_UP_DN_5M.md](docs/COMO_FUNCIONAN_APUESTAS_UP_DN_5M.md)

---

## 📡 Arquitectura de feeds en tiempo real

Tres fuentes simultáneas (menor a mayor latencia):

```
┌─────────────────────────────────────────────────────────────────┐
│  RTDS Binance/Chainlink   wss://ws-live-data.polymarket.com     │
│  BTC/USD spot + oráculo Chainlink → señal más adelantada        │
│  Latencia: ~100-500 ms (Binance); ~1-5 s (Chainlink)             │
├─────────────────────────────────────────────────────────────────┤
│  CLOB best_bid_ask push   wss://ws-subscriptions-clob.poly...   │
│  Push directo del mejor bid/ask (custom_feature_enabled=true)   │
│  Latencia: ~200 ms–1 s                                          │
├─────────────────────────────────────────────────────────────────┤
│  CLOB book snapshot       mismo endpoint                        │
│  Reconstrucción incremental; fallback si best_bid_ask pierde    │
└─────────────────────────────────────────────────────────────────┘
```

Con el precio BTC real (RTDS), el bail-out se dispara **antes** de que el libro CLOB reprecie. → [docs/APIS_Y_FEEDS.md](docs/APIS_Y_FEEDS.md)

---

## 📐 Kelly Criterion & calibración

**Kelly empírico** para dimensionar cada posición según bankroll (USDC.e en MetaMask):

```
BUDGET_PER_MARKET = bankroll × KELLY_FRACTION
```

Fracción óptima vía **Monte Carlo bootstrap** sobre mercados BTC históricos (fees reales + bail-out).

### Calibración (febrero 2026, 395 mercados, 30 días)

| Métrica | Valor |
|---------|-------|
| Volumen mediano | $156K → fill rate ~90% |
| E[ROI] por trade | +13.25% |
| **Kelly recomendado** | **13%** |
| P95 drawdown @ 13% | 15.1% |
| Exposición (2 mercados máx) | 26% del bankroll |

**5m:** Kelly recomendado 7–10%, fill modelo por defecto 78% (`PLACE_45_5M_P_BOTH_FILL_MODEL=0.78`), exposición máx (4 mercados) 40%. → [docs/KELLY_CALIBRACION.md](docs/KELLY_CALIBRACION.md), [docs/CALIBRACION_5M.md](docs/CALIBRACION_5M.md)

---

## 🛡️ Bail-out multicapa

Tres señales (comprobadas cada ciclo):

| Señal | Fuente | Condición |
|-------|--------|-----------|
| **BAIL-BTC** | RTDS Binance/Chainlink | BTC se movió ≥ BAIL_BTC_PCT% contra la posición → Sell |
| **BAIL-OUT** | CLOB best_bid_ask | Ask ganador ≥ 0.68 (5m) / 0.72 (15m), otra leg = 0 → Sell |
| **market_resolved** | CLOB WebSocket | Mercado cerrado → redeem inmediato |

Los bails son **esperados** (solo una leg llenada + precio en contra); limitan la pérdida (~-33% con taker fee). Configuración: `PLACE_45_5M_BAIL_PRICE=0.68`, `PLACE_45_5M_BAIL_BTC_PCT=0.35`, etc. → [docs/CALIBRACION_5M.md](docs/CALIBRACION_5M.md)

---

## ⚙️ Requisitos e instalación

- **Python 3.10+**
- Cuenta Polymarket (MetaMask EOA)
- USDC.e en Polygon depositado en Polymarket

```powershell
cd poly-autobetting
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Primera vez:** polymarket.com → Deposit. Luego aprobar allowance CTF (bail-out/sell):

```powershell
python scripts/approve_allowance.py
```

---

## 🔧 Configuración (.env)

```powershell
copy .env.example .env
```

Variables obligatorias: `POLYMARKET_PRIVATE_KEY`, `POLYMARKET_BUILDER_API_KEY`, `POLYMARKET_BUILDER_SECRET`, `POLYMARKET_BUILDER_PASSPHRASE`, `TELEGRAM_BOT_TOKEN` (opcional). → [Configuración completa](#-configuración-completa-env)

---

## 🚀 Ejecución

| Comando | Uso |
|---------|-----|
| `python scripts/place_45.py` | Bot BTC 15 min |
| `python scripts/place_45_5m.py` | Bot BTC 5 min (recomendado) |
| `python scripts/copy_trader.py` | Copy-trading + redeem |
| `python scripts/telegram_bot.py` | Dashboard Telegram |
| `python scripts/run_all.py` | place_45 + copy_trader + telegram |
| `python scripts/redeem_manual.py` | Redeem gasless manual |
| `python scripts/redeem_manual_onchain.py --all` | Redeem on-chain (fallback) |

Backtesting: [docs/CALIBRACION_5M.md](docs/CALIBRACION_5M.md), [docs/BACKTEST_5M.md](docs/BACKTEST_5M.md). Ejemplo:

```powershell
python scripts/backtest_kelly.py --days 30 --sims 10000 --kelly 0.13 --bail-price 0.72
python scripts/backtest_kelly.py --interval 5m --days 60 --fill-both 0.74 --bail-price 0.68 --sims 10000
```

**Fill real desde logs (5m):** para recalibrar el modelo con datos de hoy: `python scripts/parse_5m_log_fill.py --since 16` (usa `logs/bot_5m_YYYYMMDD.log`). Sugiere `PLACE_45_5M_P_BOTH_FILL_MODEL` y comando de backtest.

Tests: `pytest tests/ -v`. Auxiliares: `verify_polymarket.py`, `report_ganancias.py`.

---

## 📱 Bot Telegram — menús, ROI sesión y alertas

| Botón | Función |
|-------|---------|
| **Summary** | Balance, ROI sesión, ROI 24h |
| **Pos** | Posiciones por mercado (·15m / ·5m) |
| **Bots** | Restart, Pause/Resume, Parameters |
| **Redeem all** | Forzar redeem de todas las posiciones |
| **⚙️ Calibration** | Fill stats, Backtest 30d/14d/7d |

**Alertas push (ganancias, errores, bails):** necesitas (1) `TELEGRAM_ALLOWED_CHAT_IDS=tu_chat_id` en `.env` y (2) tener `telegram_bot.py` en ejecución. El bot lee `data/bot_alerts.jsonl` cada 15 s y envía a esos chats. **Obtener chat_id:** envía `/start` al bot → el bot te responde con la línea para `.env`. Requiere `python-telegram-bot[job-queue]` (incluido en `requirements.txt`). → [docs/TELEGRAM_BOT.md](docs/TELEGRAM_BOT.md)

---

## ⚡ Rendimiento y optimizaciones (5m)

- Cachés TTL (get_orders 3 s, balance 8 s)
- Pre-suscripción WS; cleanup_tokens cada ~20 s
- Gamma API con reintento; Kelly desde balance CLOB
- Redeem on-chain con nonce nuevo por intento; fallback tras 429 con cooldown
- Menos 429: `MAX_REDEEMS_PER_RUN=5`, `RELAYER_DELAY_BETWEEN_REDEEMS=3` s (ver [docs/EVITAR_429_RELAYER.md](docs/EVITAR_429_RELAYER.md))

---

## 📊 Backtesting y recalibración

| Cuándo | Acción |
|--------|--------|
| Cada mes | `backtest_kelly.py --days 30` |
| Cambio Polymarket | `--days 14` |
| Racha mala (>3 bails) | `--days 7` |

Regla: usar **Kelly safe**, nunca Kelly growth. → [docs/KELLY_CALIBRACION.md](docs/KELLY_CALIBRACION.md)

---

## 📁 Estructura del proyecto

```
poly-autobetting/
├── scripts/          # place_45, place_45_5m, copy_trader, telegram_bot, backtest_kelly,
│                     # redeem_*, parse_5m_log_fill (fill real desde logs), verify_polymarket, report_ganancias
├── src/bot/          # ws_book_feed, ws_btc_price_feed, dashboard, colores
├── src/utils/        # alerts (push_alert → bot_alerts.jsonl)
├── docs/             # KELLY_CALIBRACION, CALIBRACION_5M, APIS_Y_FEEDS, REDEEM_RELAYER, TELEGRAM_BOT, ...
├── data/             # session_5m.json, tg_session_5m.json, bot_alerts.jsonl (alertas para Telegram)
├── logs/             # bot_5m_YYYYMMDD.log, telegram_bot.log
├── tests/            # test_smoke (fee_rate, bail path, etc.)
├── .env.example
└── requirements.txt  # python-telegram-bot[job-queue] para alertas push
```

---

## 📋 Logs y métricas

**Colores consola:** Verde = BUY, Rojo = SELL bail-out, Cyan = Redeem, Magenta = alertas, Amarillo = saldo, Azul = info.

**Señales:** `[BAIL-BTC]`, `[BAIL-OUT]`, `[WS] market_resolved`, `[BTC-FEED] Precio apertura`. Resumen de sesión cada N ciclos (ROI, p_fill_real, redeems estimados).

---

## 🔄 Redeem gasless y fallback on-chain

- **Relayer:** 25 req/min, cuota diaria (ej. 100 tx/día). Timeout 60 s.
- **Fallback:** 429 o N fallos → redeem **on-chain** (gas POL). Cooldown configurable (ej. 12 h) antes de volver al relayer.
- **On-chain:** nonce nuevo por intento RPC para evitar "nonce too low".

→ [docs/REDEEM_RELAYER.md](docs/REDEEM_RELAYER.md), [docs/EVITAR_429_RELAYER.md](docs/EVITAR_429_RELAYER.md)

---

## 📄 Configuración completa (.env)

```env
# Credenciales
POLYMARKET_PRIVATE_KEY=...
POLYMARKET_BUILDER_API_KEY=...
POLYMARKET_BUILDER_SECRET=...
POLYMARKET_BUILDER_PASSPHRASE=...
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...

# Kelly 15m / 5m
PLACE_45_KELLY_FRACTION=0.13
PLACE_45_5M_KELLY_FRACTION=0.09
PLACE_45_5M_MAX_MARKETS=4

# Bail-out
PLACE_45_BAIL_PRICE=0.72
PLACE_45_5M_BAIL_PRICE=0.68
PLACE_45_5M_BAIL_BTC_PCT=0.35
PLACE_45_BAIL_BTC_PCT=0.5

# Fill modelo 5m (default 0.78; recalibrar con parse_5m_log_fill.py --since 16)
PLACE_45_5M_P_BOTH_FILL_MODEL=0.78

# Relayer / on-chain
RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS=3
PLACE_45_5M_MAX_REDEEMS_PER_RUN=5
PLACE_45_5M_RELAYER_DELAY_BETWEEN_REDEEMS=3
PLACE_45_5M_REDEEM_FAILURES_BEFORE_ONCHAIN=1
PLACE_45_5M_REDEEM_ONCHAIN_COOLDOWN_SECONDS=43200

# Telegram alertas (obtener chat_id: /start al bot → te lo devuelve)
TELEGRAM_ALLOWED_CHAT_IDS=123456789
```

---

<div align="center">

### ⚠️ Aviso

*Este software es con fines educativos. Operar en mercados de predicción implica riesgo de pérdida total del capital. Úsalo bajo tu responsabilidad.*

---

**Creado por xht** · [Comunidad Cryptobro](https://x.com/cryptobro) · [Twitter/X](https://x.com/cryptobro)

</div>
