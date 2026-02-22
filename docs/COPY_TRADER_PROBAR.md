# Copy_trader: cómo probar y qué adaptar (Fussy-Expedition)

## Cómo probar

### 1. Primera vez: modo preview (sin colocar órdenes)

En `.env`:

```env
COPY_TRADER_PREVIEW_MODE=true
```

Luego:

```bash
python scripts/bots/copy_trader.py
```

- El bot hace poll a la actividad del trader y **solo escribe en log** qué haría (BUY/SELL), sin colocar órdenes ni redeem.
- Revisa `logs/copy_trader_YYYYMMDD.log` para ver si detecta bien los trades y los filtros (slippage, precio, edad).
- Cuando estés conforme, pon `COPY_TRADER_PREVIEW_MODE=false` y vuelve a arrancar.

### 2. Requisitos antes de probar en vivo

- **POLYMARKET_PRIVATE_KEY** en `.env` (wallet que opera).
- **USDC.e** en CLOB suficiente para el presupuesto (p. ej. ≥ `COPY_TRADER_TOTAL_BUDGET`; con $2/mercado y pocos mercados, $50–100 suele bastar para pruebas).
- **COPY_TRADER_MIN_WALLET_RESERVE** (ej. 150): el bot no gasta por debajo de ese saldo en CLOB.

### 3. Comando directo

```bash
python scripts/bots/copy_trader.py
```

Si usas `run_all.py`, el copy_trader se arranca junto con el resto; puedes pausarlo con el archivo de pausa (Telegram → Bots).

---

## Qué adaptar según lo descubierto (study_trader)

Para **Fussy-Expedition** (`0x594edB9112f526Fa6A80b8F858A6379C8A2c1C11`) el estudio mostró:

| Hallazgo | Implicación para copy_trader |
|----------|------------------------------|
| ~99% mercados **solo BUY** (hold to resolution) | No hace falta prioridad SELL agresiva; el bot ya procesa SELL antes que BUY en el mismo ciclo. Redeem cuando resuelva está bien. |
| Vende poco; cuando vende, precio ~**0.99** | Slippage 5% está bien; no necesitamos copiar SELL a la carrera. |
| ~55% Yes/Up, ~45% No/Down | Sin cambio: copiamos el lado que él compre (BUY mismo asset). |
| Muchos mercados, trades pequeños | **MIN_TRADE_USD=0** para no filtrar trades de ~$1. **MAX_ORDER_SIZE_USD=1**, **MAX_USD_PER_MARKET=2** (1+1) ya están en el preset. |

### Preset actual en `.env` (resumen)

- **$2/mercado (1+1):** `COPY_TRADER_MAX_USD_PER_MARKET=2`, `COPY_TRADER_MAX_ORDER_SIZE_USD=1`, `COPY_TRADER_MAX_POSITION_SIZE_USD=2`.
- **No filtrar trades pequeños:** `COPY_TRADER_MIN_TRADE_USD=0`.
- **Edad máxima 10 min:** `COPY_TRADER_MAX_AGE_SECONDS=600` (no saltar por retraso del poll).
- **Slippage 5%:** `COPY_TRADER_MAX_SLIPPAGE=0.05`.
- **Precio:** `COPY_TRADER_PRICE_MIN=0.05` (rango amplio).

### Si más adelante tienes un artículo sobre el trader

Se puede afinar:

- **Filtrar por tipo de mercado** (solo ciertos slugs o categorías).
- **Prioridad por horario** (ej. no copiar en ciertas horas).
- **Límite de mercados simultáneos** (ya existe `COPY_TRADER_MAX_BUYS_PER_MARKET=2` por mercado; no hay límite global de mercados distintos salvo presupuesto).

---

## Verificar que todo está bien

1. **Estudio del trader (opcional):**
   ```bash
   python scripts/tools/study_trader.py 0x594edB9112f526Fa6A80b8F858A6379C8A2c1C11
   ```
2. **Preview:** `COPY_TRADER_PREVIEW_MODE=true` → ejecutar copy_trader → revisar log.
3. **Live:** `COPY_TRADER_PREVIEW_MODE=false` → ejecutar y vigilar primeras órdenes/redeems en log o en Polymarket.
