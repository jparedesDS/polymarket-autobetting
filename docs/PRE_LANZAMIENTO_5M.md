# Checklist pre-lanzamiento — Bot 5m (place_45_5m)

Última revisión antes de lanzar en vivo. Verificar una vez y lanzar.

## 1. Configuración mínima (.env)

- **POLYMARKET_PRIVATE_KEY** — Obligatorio. Sin esto el bot no arranca.
- **Allowance USDC** — CLOB debe poder gastar USDC.e. Si `Allowance: $0`:
  - `PLACE_45_5M_AUTO_APPROVE=true` para intentar approve automático, o
  - Ejecutar `python scripts/approve_allowance.py` una vez.
- **CTF allowance** — Necesario para bail-out (vender perdedor). Si falla con "not enough allowance":
  - `python scripts/approve_allowance.py`
- **Builder (relayer)** — Opcional pero recomendado para redeem gasless:
  - POLYMARKET_BUILDER_API_KEY, POLYMARKET_BUILDER_SECRET, POLYMARKET_BUILDER_PASSPHRASE
  - Si no están, el bot usa redeem on-chain (tú pagas gas POL).

## 2. Parámetros por defecto (ya cuadrados)

| Parámetro            | Valor  | Nota                                      |
|----------------------|--------|-------------------------------------------|
| Kelly                | 10%    | PLACE_45_5M_KELLY_FRACTION=0.10           |
| Máx. mercados        | 4      | PLACE_45_5M_MAX_MARKETS=4                  |
| Precio órdenes       | 0.45   | Fijo en código                            |
| Fill modelo          | 74%    | PLACE_45_5M_P_BOTH_FILL_MODEL=0.74         |
| Bail                 | 0.68   | PLACE_45_5M_BAIL_PRICE=0.68                |
| Bail BTC %           | 0.35%  | PLACE_45_5M_BAIL_BTC_PCT=0.35              |
| Stop-loss sesión     | 0      | Desactivado. -18 en .env si quieres tope. |

Todo lo anterior está alineado con Kelly y backtest 5m.

## 3. Qué hace el bot (resumen)

- Escanea mercados BTC 5m (btc-updown-5m-*).
- Coloca órdenes UP y DOWN a 0.45 (tamaño por Kelly desde balance CLOB).
- Máximo 4 mercados con órdenes vivas a la vez.
- Redeem: primero relayer (gasless); si falla, on-chain (1 fallo → on-chain, cooldown 12 h).
- Bail-out: si un lado gana (ask ≥ 0.68) y el otro no llenó, vende el perdedor (o por señal BTC 0.35%).
- Session summary cada 80 ciclos; sesión = total actual − balance al arranque.

## 4. Fixes aplicados (prueba definitiva)

- **clob_bal** inicializado antes del bucle principal para evitar `NameError` en el primer summary.
- **Balance/allowance** parseados de forma segura (API puede devolver int/float/string).
- Stop-loss de sesión: por defecto 0 (no bloquea); opcional `PLACE_45_5M_SESSION_STOP_LOSS_PCT=-18` en .env.

## 5. Cómo lanzar

```bash
cd c:\Users\xht\Desktop\poly-autobetting
python scripts/place_45_5m.py
```

- Log: `logs/bot_5m_YYYYMMDD.log`
- Pausar desde Telegram: crear `data/pause_place_45_5m.txt`
- Consola: tecla **r** para forzar una pasada de redeem

## 6. Qué vigilar al inicio

- Línea "Balance for orders (CLOB): $X | Allowance: $Y" — Y > 0.
- "CTF allowance OK" — necesario para bail.
- Si ves "⛔ ALLOWANCE = $0" — no colocará órdenes hasta resolver.

Listo para lanzar cuando lo anterior esté verificado.
