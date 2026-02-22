# Bot arbitraje — Roadmap y checklist

**Objetivo:** Crear un bot de arbitraje sin tocar `place_45_5m.py` ni `telegram_bot.py`.  
**Enfoque:** Aplicar lo aprendido, seguir artículos y análisis de traders vía APIs. Documentar y hacer backups para poder retomar si hay corte.

---

## Estado actual (backup de progreso)

| Paso | Estado | Fecha | Notas |
|------|--------|-------|--------|
| 0. Estructura inicial | ✅ Hecho | — | Este doc + checklist |
| 1. Recibir y analizar artículos | ✅ Hecho | — | docs/arbitrage/ARTICLES_SUMMARY.md, TRADER_ANALYSIS.md |
| 2. Analizar trader(s) vía APIs | ✅ Hecho | — | study_trader 0x594e... |
| 3. Diseño según mejores prácticas | ✅ Hecho | — | docs/ARBITRAGE_BOT_DESIGN.md |
| 4. Implementación Fase 1 (scan + log) | ✅ Hecho | — | arb_bot.py, config ARB_* |

**Última actualización:** Fase 1 implementada. Pendiente: Fase 2 (ejecución) y pruebas en vivo.

---

## Checklist general

- [x] Artículos recibidos y guardados en `docs/arbitrage/` o referenciados
- [x] Trader(s) identificados y APIs/documentación revisadas
- [x] Definición clara de “arbitraje” en nuestro contexto (mercados, flujo, riesgo)
- [x] Diseño: arquitectura, config, logs, sin tocar 5m/Telegram
- [x] Código en `scripts/bots/arb_bot.py` (nuevo script)
- [x] Config en `src/config.py` con prefijo ARB_*
- [ ] Pruebas en vivo (`python scripts/bots/arb_bot.py --once`) y Fase 2 (ejecución)

---

## Backup de sesión (por si crashea)

Se irá actualizando en cada paso importante. Ver también `docs/ARBITRAGE_BOT_BACKUP.md` cuando exista.

```
Sesión: inicio
- Creado: docs/ARBITRAGE_BOT_ROADMAP.md (este archivo)
- Siguiente: usuario pasa artículos + trader → analizar y continuar
```

---

## Próximos pasos (cuando vuelvas)

1. Probar: `python scripts/bots/arb_bot.py --once` (requiere .env con POLYMARKET_PRIVATE_KEY y opcionalmente API key/secret/passphrase).
2. Revisar logs en `logs/arb_bot_YYYYMMDD.log`.
3. Si quieres ejecución automática: implementar Fase 2 en arb_bot (place limit orders con ARB_MAX_USD_PER_TRADE y riesgo <1%).
4. No se modifica `place_45_5m.py` ni `telegram_bot.py`.
