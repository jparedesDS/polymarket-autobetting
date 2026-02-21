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

Bot que opera en mercados **UP/DOWN de 15 y 5 minutos** en Polymarket: órdenes limit BUY a 0.45 (maker), bail-out multicapa y auto-redeem gasless con fallback on-chain.

**Modo recomendado:** un solo bot (**5m**, `place_45_5m.py`) con todo el bankroll → mejor fill rate, ROI de sesión en consola y Telegram, alertas de errores y ganancias.

---

## 📑 Índice

| # | Sección |
|---|--------|
| 1 | [Requisitos e instalación](#-requisitos-e-instalación) |
| 2 | [Configuración (.env)](#-configuración-env) |
| 3 | [Ejecución](#-ejecución) |
| 4 | [Estructura del proyecto](#-estructura-del-proyecto) |
| 5 | [Bot Telegram](#-bot-telegram) |
| 6 | [Documentación](#-documentación) |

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
python scripts/tools/approve_allowance.py
```

---

## 🔧 Configuración (.env)

```powershell
copy .env.example .env
```

Variables obligatorias: `POLYMARKET_PRIVATE_KEY`, `POLYMARKET_BUILDER_API_KEY`, `POLYMARKET_BUILDER_SECRET`, `POLYMARKET_BUILDER_PASSPHRASE`. Opcional: `TELEGRAM_BOT_TOKEN`. Ver `.env.example` y [docs/checklists/COMO_OBTENER_CREDENCIALES.md](docs/checklists/COMO_OBTENER_CREDENCIALES.md).

---

## 🚀 Ejecución

| Comando | Uso |
|---------|-----|
| `python scripts/bots/place_45.py` | Bot BTC 15 min |
| `python scripts/bots/place_45_5m.py` | Bot BTC 5 min (recomendado) |
| `python scripts/bots/copy_trader.py` | Copy-trading + redeem |
| `python scripts/bots/telegram_bot.py` | Dashboard Telegram |
| `python scripts/run_all.py` | place_45 + copy_trader + telegram (3 ventanas) |
| `python scripts/redeem/redeem_manual.py` | Redeem gasless manual |
| `python scripts/redeem/redeem_manual_onchain.py --all` | Redeem on-chain (fallback) |

**Con auto-reinicio:** `python scripts/run/run_bot_loop.py place_45_5m` o `python scripts/run/run_place_45_5m_loop.py`.

**Utilidades:** `python scripts/tools/verify_polymarket.py`, `python scripts/tools/report_ganancias.py`, `python scripts/tools/ver_ganancias.py`.

**Kelly / Monte Carlo y datasets:**  
`python scripts/tools/backtest_kelly.py --days 30 --sims 10000` ·  
`python scripts/tools/download_dataset.py --days 60 --interval 5m` ·  
`python scripts/tools/analyse_dataset.py data/dataset_5m_60d.csv` ·  
`python scripts/tools/parse_5m_log_fill.py --since 16` (fill real desde log 5m).

---

## 📁 Estructura del proyecto

```
poly-autobetting/
├── .env                    # Credenciales (no versionado)
├── data/                   # Estado (restart_request, session_5m.json, PIDs, etc.)
├── logs/                   # Logs por script
├── src/                    # Código compartido
│   ├── paths.py
│   ├── polygon_rpc.py
│   ├── redeem_onchain.py
│   └── bot/                # colores, fee_rate, ws_book_feed, ws_btc_price_feed, dashboard, balance_log
├── scripts/
│   ├── bots/               # place_45, place_45_5m, copy_trader, telegram_bot
│   ├── redeem/             # redeem_manual, redeem_manual_onchain, normal, neg_risk
│   ├── tools/              # verify_polymarket, report_ganancias, approve_allowance, study_trader, ver_ganancias
│   └── run/                # run_all, run_bot_loop, run_*_loop
└── docs/
    ├── STRUCTURE.md        # Árbol detallado y uso
    ├── checklists/         # TELEGRAM, INSTALAR_PYTHON, COMO_OBTENER_CREDENCIALES, etc.
    └── ...                 # REDEEM_RELAYER, EVITAR_429_RELAYER, TELEGRAM_BOT, etc.
```

Detalle: [docs/STRUCTURE.md](docs/STRUCTURE.md).

---

## 📱 Bot Telegram

| Botón | Función |
|-------|---------|
| **Summary** | Balance, ROI sesión, ROI 24h |
| **Pos** | Posiciones por mercado |
| **Bots** | Restart, Pause/Resume, Parameters (place_45, place_45_5m, copy_trader) |
| **Redeem** | Relayer gasless u On-chain |
| **Calibration** | Fill stats, Backtest (si está instalado `backtest_kelly.py`) |

Alertas push: configura `TELEGRAM_ALLOWED_CHAT_IDS` en `.env`. Ver [docs/TELEGRAM_BOT.md](docs/TELEGRAM_BOT.md) y [docs/checklists/TELEGRAM_CHECKLIST.md](docs/checklists/TELEGRAM_CHECKLIST.md).

---

## 📄 Documentación

- **Checklists:** [docs/checklists/](docs/checklists/) — Telegram, instalación, credenciales, recovery, auditoría.
- **Redeem:** [docs/REDEEM_RELAYER.md](docs/REDEEM_RELAYER.md), [docs/EVITAR_429_RELAYER.md](docs/EVITAR_429_RELAYER.md).
- **Estructura:** [docs/STRUCTURE.md](docs/STRUCTURE.md).

---

<div align="center">

### ⚠️ Aviso

*Este software es con fines educativos. Operar en mercados de predicción implica riesgo de pérdida total del capital. Úsalo bajo tu responsabilidad.*

---

**Creado por xht** · [Comunidad Cryptobro](https://x.com/cryptobro) · [Twitter/X](https://x.com/cryptobro)

</div>
