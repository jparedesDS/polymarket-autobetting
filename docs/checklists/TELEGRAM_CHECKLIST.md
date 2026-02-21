# Checklist — Bot de Telegram

Documentación completa (BotFather, scripts, botones, alertas): **[docs/TELEGRAM_BOT.md](docs/TELEGRAM_BOT.md)**.

## Antes de arrancar
- [ ] Crear bot con [@BotFather](https://t.me/BotFather) (`/newbot`) y copiar el **token**.
- [ ] En `.env`: `TELEGRAM_BOT_TOKEN=tu_token`.
- [ ] (Opcional) `TELEGRAM_ALLOWED_CHAT_IDS=tu_chat_id` — restringe quién puede usar el bot.

## Ejecución (elegir una)
- [ ] **Solo Telegram:** `python scripts/telegram_bot.py`
- [ ] **Telegram con auto-reinicio:** `python scripts/run_telegram_bot_loop.py`
- [ ] **Los 3 bots (place_45 + copy_trader + telegram):** `python scripts/run_all.py` — así los botones Restart sí reinician.

En Telegram: enviar **/start**.

## Botones
- **Summary** — Dashboard (wallet, USDC.e, POL, pos, ROI 24h).
- **Pos** — Lista de posiciones.
- **Bots** — place_45 / copy_trader: Restart, Pause/Resume, Parameters. Tras la acción vuelve a Summary con ✅/❌.
- **Redeem all** — Ejecuta redeem manual; muestra "en curso" y al terminar vuelve a Summary con ✅ o ❌.

## Si algo falla
- `logs/telegram_bot.log`
- `.env` con `POLYMARKET_PRIVATE_KEY` (y Builder si usas Redeem) para dashboard y redeem.
- Para que Restart reinicie place_45/copy_trader: arrancar con `run_all.py` o launchers con PID.
