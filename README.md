<div align="center">

# 🎯 Poly-Autobetting

**Bot de trading automático para mercados de predicción BTC en Polymarket**

*Maker @ 45¢ · Bail-out multicapa · Redeem gasless · 15m & 5m*

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![Polymarket](https://img.shields.io/badge/Polymarket-Polygon-8B5CF6.svg)](https://polymarket.com)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

---

### ✅ Recomendación actual (100% fiable)

**Bot 5m** (`place_45_5m`) + **Telegram** — es la configuración recomendada y estable. El resto de componentes (15m, copy_trader, run_all) están en el repo pero no son la opción principal.

---

### 👤 Autor

**jparedesDS** — versión oficial · [GitHub](https://github.com/jparedesDS)

*Si compartes o adaptas el proyecto, agradecemos crédito al autor y a la comunidad.*

---

</div>

## 📌 Resumen

Bot que opera en mercados **UP/DOWN de 15 y 5 minutos** en Polymarket: órdenes limit BUY a 0.45 (maker), bail-out multicapa y auto-redeem gasless con fallback on-chain.

**Qué usar ahora:** un solo bot **5m** (`place_45_5m.py`) con todo el bankroll y el **bot Telegram** para dashboard, alertas y controles. Es la opción **recomendada y 100% fiable**. El bot 15m y copy_trader siguen en el código pero no son la configuración principal.

---

## 📦 Qué hay en el proyecto

| Tipo | Componente | Descripción |
|------|------------|-------------|
| **Bot** | **place_45_5m** | BTC 5 min — **recomendado y fiable** |
| Bot | place_45 | BTC 15 min (disponible, no recomendado como principal) |
| Bot | copy_trader | Copy-trading + redeem (disponible, no principal) |
| Bot | telegram_bot | Dashboard, alertas, Bots (restart/pause), Parámetros, Redeem, Calibration |
| Run | run_bot_loop, run_place_45_5m_loop | Auto-reinicio del bot 5m |
| Run | run_all | place_45 + copy_trader + telegram (3 ventanas; no recomendado como setup principal) |
| Redeem | redeem_manual, redeem_manual_onchain | Redeem gasless u on-chain manual |
| Tools | approve_allowance, verify_polymarket, report_ganancias, ver_ganancias | Utilidades y reporting |
| Tools | backtest_kelly, download_dataset, analyse_dataset, parse_5m_log_fill | Kelly, datasets, fill real desde log |
| Docs | checklists, TELEGRAM_BOT, REDEEM, STRUCTURE, CONFIG_CHECKLIST, etc. | Documentación y guías |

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

### Recomendado (100% fiable): Bot 5m + Telegram

```powershell
# Terminal 1: bot 5m (con auto-reinicio opcional)
python scripts/run/run_bot_loop.py place_45_5m

# Terminal 2: Telegram (dashboard, alertas, controles)
python scripts/bots/telegram_bot.py
```

O un solo bot 5m sin loop: `python scripts/bots/place_45_5m.py`.

### Resto de componentes

| Comando | Uso |
|---------|-----|
| `python scripts/bots/place_45.py` | Bot BTC 15 min |
| `python scripts/bots/copy_trader.py` | Copy-trading + redeem |
| `python scripts/run_all.py` | place_45 + copy_trader + telegram (3 ventanas) |
| `python scripts/redeem/redeem_manual.py` | Redeem gasless manual |
| `python scripts/redeem/redeem_manual_onchain.py --all` | Redeem on-chain (fallback) |

**Utilidades:** `python scripts/tools/verify_polymarket.py`, `python scripts/tools/report_ganancias.py`, `python scripts/tools/ver_ganancias.py`.

**Kelly / datasets / fill real:**  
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
│   ├── config.py
│   ├── polygon_rpc.py
│   ├── redeem_onchain.py
│   └── bot/                # fee_rate, ws_book_feed, ws_btc_price_feed, etc.
├── scripts/
│   ├── bots/               # place_45, place_45_5m, copy_trader, telegram_bot
│   ├── redeem/             # redeem_manual, redeem_manual_onchain, normal, neg_risk
│   ├── tools/              # verify_polymarket, report_ganancias, approve_allowance, backtest_kelly, etc.
│   └── run/                # run_bot_loop, run_place_45_5m_loop, run_all, bots
└── docs/
    ├── STRUCTURE.md        # Árbol detallado y uso
    ├── CONFIG_CHECKLIST.md # Fill real, presets Fill ≤40%, etc.
    ├── checklists/         # TELEGRAM, INSTALAR_PYTHON, COMO_OBTENER_CREDENCIALES, etc.
    └── ...                 # REDEEM_RELAYER, EVITAR_429_RELAYER, TELEGRAM_BOT, KELLY, etc.
```

Detalle: [docs/STRUCTURE.md](docs/STRUCTURE.md).

---

## 📱 Bot Telegram

| Botón | Función |
|-------|---------|
| **Summary** | Balance, ROI sesión, ROI 24h |
| **Pos** | Posiciones por mercado |
| **Bots** | Por bot: Restart, Pause/Resume, Parámetros. **5m:** presets **Fill ≤40%** / **Fill normal** (cambia .env). Parada segura. |
| **Redeem** | Relayer gasless u On-chain |
| **Calibration** | Fill stats (log), Backtest Kelly |

Alertas push: configura `TELEGRAM_ALLOWED_CHAT_IDS` en `.env`. Ver [docs/TELEGRAM_BOT.md](docs/TELEGRAM_BOT.md) y [docs/checklists/TELEGRAM_CHECKLIST.md](docs/checklists/TELEGRAM_CHECKLIST.md).

---

## 📄 Documentación

- **Checklists:** [docs/checklists/](docs/checklists/) — Telegram, instalación, credenciales, recovery, auditoría.
- **Config / Fill:** [docs/CONFIG_CHECKLIST.md](docs/CONFIG_CHECKLIST.md) — Fill real, presets cuando fill ≤40%.
- **Redeem:** [docs/REDEEM_RELAYER.md](docs/REDEEM_RELAYER.md), [docs/EVITAR_429_RELAYER.md](docs/EVITAR_429_RELAYER.md).
- **Estructura:** [docs/STRUCTURE.md](docs/STRUCTURE.md).

---

<div align="center">

### ⚠️ Aviso

*Este software es con fines educativos. Operar en mercados de predicción implica riesgo de pérdida total del capital. Úsalo bajo tu responsabilidad.*

---

**Creado por jparedesDS** · [GitHub](https://github.com/jparedesDS)

</div>
