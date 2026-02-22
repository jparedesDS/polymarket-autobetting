# Checklist de configuración (.env) — repo oficial

Usa esta lista para comprobar que tu `.env` en **poly-autobetting-oficial** tiene todo lo necesario. No hace falta definir cada variable: las que no pongas usan el valor por defecto indicado.

---

## Obligatorio (todos los bots)

| Variable | Descripción | Ejemplo |
|----------|-------------|---------|
| `POLYMARKET_PRIVATE_KEY` | Clave privada de la wallet | `0x...` |

---

## CLOB (recomendado)

Si están vacías, algunas funciones derivan credenciales; para operar estable es mejor rellenarlas.

| Variable | Descripción |
|----------|-------------|
| `POLYMARKET_API_KEY` | API key CLOB |
| `POLYMARKET_API_SECRET` | API secret |
| `POLYMARKET_PASSPHRASE` | Passphrase |

---

## Polygon RPC (opcional)

Por defecto se usa `polygon.drpc.org`. Solo necesitas definir si quieres otra URL o si da 429.

| Variable | Default |
|----------|---------|
| `POLYGON_RPC` | (vacío = drpc) |

---

## Kelly Criterion (place_45 y place_45_5m)

**Recomendado:** tenerlas definidas para que el sizing sea el mismo que en la doc y en backtest.

| Variable | Default | Uso |
|----------|---------|-----|
| `PLACE_45_KELLY_ENABLED` | `true` | Activa Kelly en bot 15m |
| `PLACE_45_KELLY_FRACTION` | `0.15` | Fracción de bankroll por mercado (15m) |
| `PLACE_45_5M_KELLY_ENABLED` | `true` | Activa Kelly en bot 5m |
| `PLACE_45_5M_KELLY_FRACTION` | `0.10` | Fracción de bankroll por mercado (5m) |

Puedes calibrar con:  
`python scripts/tools/backtest_kelly.py --days 30 --sims 10000 --kelly 0.11`

---

## place_45 (15m)

| Variable | Default | Notas |
|----------|---------|--------|
| `PLACE_45_LOOP_INTERVAL_SECONDS` | `0.25` | |
| `PLACE_45_REDEEM_INTERVAL_SECONDS` | `60` | |
| `PLACE_45_BAIL_PRICE` | `0.68` | Precio de bail-out |
| `PLACE_45_P_BOTH_FILL_MODEL` | `0.82` | Fill rate modelo (para métricas) |
| `PLACE_45_SESSION_STOP_LOSS_PCT` | `0` | 0 = desactivado |
| `PLACE_45_MIN_WALLET_RESERVE` | `50` | Mínimo a dejar en wallet |
| `PLACE_45_DASHBOARD` | `false` | Consola visual |
| `PLACE_45_AUTO_APPROVE` | `false` | Auto approve allowance |

---

## place_45_5m

| Variable | Default | Notas |
|----------|---------|--------|
| `PLACE_45_5M_LOOP_INTERVAL_SECONDS` | `0.25` | |
| `PLACE_45_5M_SESSION_STOP_LOSS_PCT` | `0` | |
| `PLACE_45_5M_MAX_MARKETS` | `4` | Mercados simultáneos |
| `PLACE_45_5M_MAX_BUDGET_PER_MARKET` | `0` | 0 = Kelly (respeta backtest/Monte Carlo); 12 = apuesta fija 6+6 USD |
| `PLACE_45_5M_BAIL_PRICE` | `0.68` | Si no está, usa `PLACE_45_BAIL_PRICE` |
| `PLACE_45_5M_P_BOTH_FILL_MODEL` | `0.78` | Fill rate modelo 5m |
| `PLACE_45_5M_MIN_WALLET_RESERVE` | `50` | |
| `PLACE_45_5M_REDEEM_INTERVAL_SECONDS` | `30` | |
| `PLACE_45_5M_REDEEM_STATUS_POLL_INTERVAL` | `2` | Segundos entre comprobaciones de estado de redeem; bajar a `1` si quieres feedback más rápido |
| `PLACE_45_5M_MAX_REDEEMS_PER_RUN` | `5` | |
| `PLACE_45_5M_AUTO_APPROVE` | `false` | |

**TTL / caché (internos en código, no .env):** live_orders 3s, token_bal 6s, clob_bal 8s, market_info 20s (máx. 64 entradas). Para revisar una sesión: `python scripts/tools/analyze_5m_log.py [logs/bot_5m_YYYYMMDD.log]`.

Otras (redeem relayer, timeouts, onchain) tienen defaults razonables; solo definirlas si quieres cambiar comportamiento.

---

## Builder Relayer (redeem gasless)

Opcional. Si no usas relayer, los redeems pueden hacerse on-chain con gas.

| Variable | Descripción |
|----------|-------------|
| `POLYMARKET_BUILDER_API_KEY` | |
| `POLYMARKET_BUILDER_SECRET` | |
| `POLYMARKET_BUILDER_PASSPHRASE` | |
| `RELAYER_DELAY_BETWEEN_REDEEMS_SECONDS` | Default `3` |

---

## Telegram

| Variable | Descripción |
|----------|-------------|
| `TELEGRAM_BOT_TOKEN` | Token de BotFather |
| `TELEGRAM_ALLOWED_CHAT_IDS` | IDs separados por coma (ej. `123,456`). Obtener con /start y getUpdates |
| `TELEGRAM_SUMMARY_AFTER_ALERT_SECONDS` | `120` — Segundos tras una alerta para reenviar el dashboard y que quede como último mensaje |

Opcionales: `TELEGRAM_BOT_START_DELAY`, `TELEGRAM_BOT_UNDER_LOOP`, `TELEGRAM_BOT_UNDER_RUN_ALL` (para tests).

---

## Copy trader

Solo si usas copy_trader:

| Variable | Ejemplo / default |
|----------|-------------------|
| `COPY_TRADER_USER_ADDRESSES` | `0x...,0x...` |
| `COPY_TRADER_PROXY_WALLET` | Tu EOA o proxy |
| `COPY_TRADER_STRATEGY` | `PERCENTAGE` |
| `COPY_TRADER_COPY_SIZE` | `6` |
| `COPY_TRADER_MAX_ORDER_SIZE_USD` | `5` |
| `COPY_TRADER_FETCH_INTERVAL` | `0.5` |
| `COPY_TRADER_REDEEM_INTERVAL_SECONDS` | `900` |
| `COPY_TRADER_MAX_REDEEMS_PER_RUN` | `5` |

---

## CTF y Fill real (place_45 / place_45_5m)

**CTF (Conditional Token Framework)**  
- Necesario **desde el principio** para que bail-out y SELL funcionen. Si no está aprobado, las ventas (bail) fallan con "sin allowance CTF".
- El bot comprueba CTF al arrancar; si `PLACE_45_5M_AUTO_APPROVE=true` y falta CTF, intenta aprobar on-chain. Tras aprobar, conviene reiniciar para que verifique de nuevo.
- Una vez: `python scripts/tools/approve_allowance.py` (o auto-approve al inicio).

**Fill real bajo (25–40%) / muchas patas únicas**  
- **Fill real** = de los mercados ya resueltos (par completo + single leg + bail), qué % tuvo **ambas patas** llenas.
- Si sale bajo, suele ser por **muchos single leg**: solo llenó UP o solo DN (liquidez/timing). No es un bug del contador.
- Puedes bajar `PLACE_45_5M_P_BOTH_FILL_MODEL` para que Kelly no asuma tanto fill, o revisar horario/liquidez.

**Si fill real ≤ 40%** (reducir exposición; E[ROI] por trade será negativo):
| Variable | Valor recomendado |
|----------|-------------------|
| `PLACE_45_5M_P_BOTH_FILL_MODEL` | `0.40` |
| `PLACE_45_5M_KELLY_FRACTION` | `0.04` (4%) |
| `PLACE_45_5M_MAX_MARKETS` | `2` |
Opcional: pausar el bot hasta que el fill suba (ej. horario con más liquidez).

---

## Resumen rápido “mismo que oficial”

Para que la configuración sea la misma que la del repo oficial (Kelly y demás):

1. **Obligatorio:** `POLYMARKET_PRIVATE_KEY`, y CLOB (`POLYMARKET_API_KEY`, `POLYMARKET_API_SECRET`, `POLYMARKET_PASSPHRASE`) si vas a operar.
2. **Kelly:**  
   `PLACE_45_KELLY_ENABLED=true`, `PLACE_45_KELLY_FRACTION=0.15`,  
   `PLACE_45_5M_KELLY_ENABLED=true`, `PLACE_45_5M_KELLY_FRACTION=0.10`.
3. **Bail/fill (opcional pero recomendado):**  
   `PLACE_45_BAIL_PRICE=0.68`, `PLACE_45_P_BOTH_FILL_MODEL=0.82`,  
   `PLACE_45_5M_BAIL_PRICE=0.68`, `PLACE_45_5M_P_BOTH_FILL_MODEL=0.78`.
4. **Telegram:** `TELEGRAM_BOT_TOKEN` y `TELEGRAM_ALLOWED_CHAT_IDS` si quieres alertas.
5. **Relayer:** solo si usas redeem gasless (Builder API).

Si tu `.env` tiene al menos lo del punto 1 y 2, la configuración es la misma que la oficial en lo esencial (Kelly y bots place_45/place_45_5m). El resto son opcionales o tienen valores por defecto.
