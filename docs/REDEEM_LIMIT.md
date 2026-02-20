# Límite de redeems (100 tx/día)

El relayer gasless de Polymarket suele tener un **límite de ~100 transacciones al día** por cuenta. Cada **redeem = 1 tx** (un mercado/conditionId por transacción).

## Reparto recomendado

| Bot           | Redeems/día aprox. | Config recomendada |
|---------------|---------------------|--------------------|
| **place_45**  | ~20–40              | `PLACE_45_MAX_REDEEMS_PER_RUN=5` (opcional) |
| **place_45_5m** | ~20–40            | `PLACE_45_5M_MAX_REDEEMS_PER_RUN=5` (opcional) |
| **copy_trader** | ~30–50             | `COPY_TRADER_MAX_REDEEMS_PER_RUN=5`, `COPY_TRADER_REDEEM_INTERVAL_SECONDS=600` |

- **place_45** y **place_45_5m**: pocos mercados por ciclo (1–4); el límite por pasada evita picos. Por defecto 0 = sin límite.
- **copy_trader**: puede tener muchos mercados; conviene **limitar por pasada** y **espaciar** las pasadas (REDEEM_INTERVAL alto).

## Variables de entorno

- **COPY_TRADER_MAX_REDEEMS_PER_RUN** — Máx. redeems por pasada (default: 5). 0 = sin límite.
- **COPY_TRADER_REDEEM_INTERVAL_SECONDS** — Segundos entre pasadas de redeem (default: 90). Con 100 tx/día: 600 (10 min) o 900 (15 min).
- **PLACE_45_MAX_REDEEMS_PER_RUN** — Máx. por pasada en place_45 (default: 0). Ej. 5 si quieres cap.
- **PLACE_45_5M_MAX_REDEEMS_PER_RUN** — Igual para place_45_5m (default: 0).

## Ejemplo .env para ~100 tx/día

```env
# copy_trader: menos pasadas, máximo 5 redeems por pasada
COPY_TRADER_REDEEM_INTERVAL_SECONDS=600
COPY_TRADER_MAX_REDEEMS_PER_RUN=5

# Opcional: limitar picos en place_45 y 5m
PLACE_45_MAX_REDEEMS_PER_RUN=5
PLACE_45_5M_MAX_REDEEMS_PER_RUN=5
```

Si aun así te pasas (429), sube REDEEM_INTERVAL o baja MAX_REDEEMS_PER_RUN. También puedes usar **Redeem all** (botón Telegram o tecla `r`) de forma puntual en lugar de dejar que los bots rediman todo el rato.
