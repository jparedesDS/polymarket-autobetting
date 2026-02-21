# Checklist: Bot Copy-Trading unificado (poly-autobetting)

**Objetivo:** Unificar run_bot_only + run_redeem_only en un solo script dentro de poly-autobetting, usando la misma lógica de sell/redeem que place_45 (sin tocar place_45 ni place_45_5m).

---

## Reglas

- [ ] **NO modificar** `scripts/place_45.py`, `scripts/place_45_5m.py`, ni `src/bot/ws_book_feed.py`
- [ ] Sell: mismo estilo que place_45 (`sell_at_bid` → mejor bid, SELL limit)
- [ ] Redeem: mismo estilo que place_45 (relayer gasless, `redeem_market` + `try_redeem_all` conceptual)
- [ ] Un solo proceso: copy-trading (poll activity + ejecutar) + redeem en el mismo bucle

---

## Checklist de implementación

### 1. Entorno y configuración
- [x] Usar `PROJECT_ROOT`, `.env`, `load_dotenv` como en place_45
- [x] Clave: `POLYMARKET_PRIVATE_KEY` (igual que place_45)
- [x] Opcional: `POLYMARKET_BUILDER_*` para redeem gasless
- [x] Nuevas vars copy-trading: `COPY_TRADER_USER_ADDRESSES` (traders a copiar), `COPY_TRADER_PROXY_WALLET` (nuestra wallet; puede ser la misma que EOA)

### 2. CLOB client
- [x] Crear cliente igual que place_45: `py_clob_client.ClobClient`, `derive_api_key`, `set_api_creds`, chain_id=137

### 3. Relayer (redeem gasless)
- [x] Inicializar como place_45: `init_relayer()` con `POLYMARKET_BUILDER_*`; si no hay creds, redeem desactivado

### 4. Sell (venta al mejor bid)
- [x] Implementar `sell_at_bid(client, token_id, shares, side_label)` como en place_45 (book.bids[0], OrderArgs SELL, post_order GTD)

### 5. Redeem (posiciones resueltas)
- [x] Implementar `redeem_market(relayer, condition_id, neg_risk)` como en place_45 (NegRiskAdapter o CTF, SafeTransaction, relayer.execute)
- [x] Bucle tipo `try_redeem_all`: obtener posiciones nuestras (data-api positions?user=), filtrar cerradas/redeemable, llamar redeem_market

### 6. Copy-trading (origen de trades)
- [x] Sin MongoDB: poll `https://data-api.polymarket.com/activity?user={addr}&type=TRADE&limit=100`
- [x] Llevar en memoria `last_timestamp_by_trader`; primer poll solo fija last_ts (no ejecuta historial)
- [x] Por cada trade nuevo: si BUY → place_buy (COPY_SIZE_USD); si SELL y tenemos posición → sell_at_bid (merge)

### 7. Unificación bot + redeem
- [x] Un solo `async def run()`: bucle que (1) poll activity, (2) ejecuta trades pendientes, (3) cada N s ejecuta redeem de posiciones resueltas
- [x] Logging: `C` (colores), log a `logs/copy_trader_YYYYMMDD.log`

### 8. Verificación final
- [ ] place_45.py y place_45_5m.py sin cambios
- [ ] `python scripts/place_45.py` (o verify) sigue funcionando
- [ ] `python scripts/copy_trader.py` arranca y hace poll + redeem (aunque no haya trades)

---

## Si el programa crashea

1. Revisar este checklist y marcar el último ítem completado.
2. Continuar por el siguiente ítem de la sección correspondiente (Entorno, CLOB, Relayer, Sell, Redeem, Copy-trading, Unificación, Verificación).
3. No alterar place_45 / place_45_5m / ws_book_feed.

---

## Origen del código de referencia

- Bot: `C:\Users\xht\Desktop\POLYMARKET\MuseumOfBees-single-trader\polymarket-copy-trading-bot-1.0.0\polymarket-copy-trading-bot\src\scripts\run_bot_only.py` + `src\main.py` + `src\services\trade_executor.py` + `src\services\trade_monitor.py`
- Redeem: `src\scripts\run_redeem_only.py` + `src\scripts\position\redeem_activate.py`
- Estilo poly-autobetting: `scripts/place_45.py` (sell_at_bid, redeem_market, try_redeem_all, init_relayer, C, logging)
