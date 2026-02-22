# Bot arbitraje — Backup de progreso

Este archivo se actualiza en cada paso importante para poder retomar si la sesión se corta.

---

## Historial de backups

### Backup 1 — Inicio (antes de recibir artículos)

- **Hecho:**
  - `docs/ARBITRAGE_BOT_ROADMAP.md` creado (roadmap + checklist).
  - `docs/ARBITRAGE_BOT_BACKUP.md` creado (este archivo).
- **Pendiente:**
  - Usuario envía artículos y datos del trader.
  - Analizar artículos y trader(s) vía APIs.
  - Diseño y luego implementación.

- **Siguiente acción al retomar:** Pedir o localizar los artículos y el trader; luego analizar y documentar en `docs/arbitrage/`.

---

### Backup 2 — Diseño + Fase 1 implementada

- **Hecho:**
  - `docs/ARBITRAGE_BOT_DESIGN.md`: diseño (Gamma + CLOB, umbral, config ARB_*, Fase 1/2).
  - `src/config.py`: variables ARB_THRESHOLD, ARB_FEE_ESTIMATE, ARB_SCAN_INTERVAL_SECONDS, ARB_MAX_MARKETS_PER_SCAN, ARB_MAX_USD_PER_TRADE, ARB_ENABLE_EXECUTION, ARB_GAMMA_HTTP_TIMEOUT, ARB_CLOB_HTTP_TIMEOUT.
  - `scripts/bots/arb_bot.py`: fetcher Gamma (/markets), orderbook CLOB por token, detección |1 - (ask_yes + ask_no)| > threshold + fee, log de oportunidades; modo `--once` para un solo ciclo.
- **Pendiente:**
  - Fase 2: ejecución (place limit orders) con ARB_MAX_USD_PER_TRADE y control de riesgo.
  - Probar en vivo: `python scripts/bots/arb_bot.py --once`.
- **Siguiente acción al retomar:** Ejecutar `arb_bot.py --once` para validar; luego implementar ejecución si se desea.

---
