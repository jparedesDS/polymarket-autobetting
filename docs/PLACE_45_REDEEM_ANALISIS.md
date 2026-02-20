# place_45: ¿Hace falta hacer redeem tan seguido?

## Cómo está ahora

- El bucle corre **cada 5 segundos** (`await asyncio.sleep(5)`).
- En **cada vuelta** se llama a `try_redeem_all`: se revisan todos los mercados en `past_markets` y se redime solo lo que está **cerrado**, con balance y aún no redimido.
- Son mercados **BTC 15m**: cada mercado abre, se resuelve a los 15 min y luego puedes redimir (1 tx por mercado, una sola vez).

## ¿Qué aporta revisar cada 5 s?

- **Número de tx:** no cambia. Cada mercado se redime **una vez**. Revisar cada 5 s solo hace que ese único redeem pase a hacerse ~5–10 s después del cierre en vez de, por ejemplo, 1 min después.
- **Dinero:** da igual. El redeem no paga más ni menos por hacerse antes o después.
- **Siguiente mercado:** el siguiente 15m empieza 15 min más tarde. Tener el USDC de vuelta en 10 s o en 2 min no cambia nada para el siguiente trade.

Conclusión: para mercados de **15 minutos no hace falta** revisar redeem cada 5 s. Con revisar cada **60 s** (o incluso 120 s) es suficiente: sigues redimiendo cada mercado una vez, solo un poco más tarde, sin perjuicio.

## Desventaja de revisar cada 5 s

- Más **llamadas a la API**: `get_market_info` y `check_token_balance` para cada `past_market` cada 5 s. Con muchos mercados en `past_markets` son muchas peticiones innecesarias.

## Recomendación

- Añadir un **intervalo de redeem** en place_45 (ej. 60 s): solo ejecutar `try_redeem_all` cuando hayan pasado N segundos desde el último intento.
- Así mantienes el mismo número de redeems (y de tx) y reduces carga de API. Para 15m no pierdes ningún beneficio.
