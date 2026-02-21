# Estructura del proyecto

```
poly-autobetting/
├── .env                    # Credenciales (no versionado)
├── data/                   # Estado persistente (restart_request, roi_baseline, etc.)
├── logs/                   # Logs por script y ganancias_bots.json
├── src/                    # Código compartido (módulos importables)
│   ├── __init__.py
│   ├── paths.py            # get_project_root() para scripts
│   ├── polygon_rpc.py
│   ├── redeem_onchain.py   # Redeem on-chain (usado por redeem_manual_onchain y por Telegram "Redeem all" si aplica)
│   └── bot/
│       ├── __init__.py
│       ├── colores.py
│       ├── balance_log.py
│       └── dashboard.py
├── scripts/
│   ├── run_all.py          # Redirige a run/run_all.py (compatibilidad)
│   ├── run_bot_loop.py     # Redirige a run/run_bot_loop.py
│   ├── redeem/             # Scripts de redención (gasless y on-chain)
│   │   ├── redeem_manual.py
│   │   ├── redeem_manual_normal.py
│   │   ├── redeem_manual_neg_risk.py
│   │   └── redeem_manual_onchain.py
│   ├── tools/              # Utilidades (verificación, reportes, approve)
│   │   ├── verify_polymarket.py
│   │   ├── report_ganancias.py
│   │   ├── approve_allowance.py
│   │   ├── study_trader.py
│   │   └── ver_ganancias.py
│   │   ├── backtest_kelly.py   # Monte Carlo / Kelly
│   │   ├── parse_5m_log_fill.py
│   │   ├── download_dataset.py
│   │   └── analyse_dataset.py
│   ├── run/                # Lanzadores (run_all, run_bot_loop, loops por bot)
│   │   ├── run_all.py
│   │   ├── run_bot_loop.py
│   │   ├── run_place_45_loop.py
│   │   ├── run_copy_trader_loop.py
│   │   └── run_telegram_bot_loop.py
│   └── bots/               # Bots (place_45, copy_trader, telegram_bot)
│       └── .gitkeep        # place_45.py, copy_trader.py, etc. van aquí
└── docs/
    ├── STRUCTURE.md        # Este archivo
    ├── checklists/        # Checklists y guías (TELEGRAM, INSTALAR_PYTHON, etc.)
    └── ...                 # Resto de documentación técnica
```

## Uso típico

- **Redeem manual (gasless):** `python scripts/redeem/redeem_manual.py`
- **Redeem on-chain:** `python scripts/redeem/redeem_manual_onchain.py --all`
- **Verificar Polymarket:** `python scripts/tools/verify_polymarket.py`
- **Ver ganancias:** `python scripts/tools/ver_ganancias.py`
- **Lanzar todos los bots:** `python scripts/run_all.py` o `python scripts/run/run_all.py`
- **Un bot con reinicio:** `python scripts/run/run_bot_loop.py place_45`
- **Kelly / Monte Carlo:** `python scripts/tools/backtest_kelly.py --days 30 --sims 10000`
- **Dataset (descargar):** `python scripts/tools/download_dataset.py --days 60 --interval 5m`
- **Analizar dataset:** `python scripts/tools/analyse_dataset.py data/dataset_5m_60d.csv`
- **Fill real desde log 5m:** `python scripts/tools/parse_5m_log_fill.py --since 16`

Los bots (`place_45.py`, `copy_trader.py`, `telegram_bot.py`) se colocan en `scripts/bots/`; los launchers en `scripts/run/` los ejecutan desde ahí.

**Telegram:** El botón "Redeem all" del bot de Telegram ejecuta el redeem manual (gasless y/o on-chain). Para que `scripts/redeem/redeem_manual_onchain.py` funcione (y cualquier flujo de redeem on-chain desde Telegram), debe existir el módulo `src/redeem_onchain.py` en el proyecto.
