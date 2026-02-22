# Copy trader: APIs y mejoras

Resumen de cómo trabaja nuestro copy_trader (alineado con el enfoque “informed trader” / artículo de referencia), qué APIs usa, mejoras ya aplicadas y opciones de cambio o API distinta.

---

## Cómo trabaja hoy

1. **Data API** (`https://data-api.polymarket.com`)
   - **GET /activity** — actividad del trader a copiar.
   - Parámetros: `user` (wallet), `type=TRADE`, `limit` (ej. 200). Desde el 2º poll también `start=last_ts+1` para pedir solo trades nuevos.
   - Uso: poll cada `FETCH_INTERVAL` (ej. 0.2–0.3 s), en paralelo por cada dirección en `COPY_TRADER_USER_ADDRESSES`.
   - Filtros nuestro lado: slippage, precio min/max, antigüedad, tamaño mínimo, skip BTC 15m/5m, patrón arb, tope por mercado/posición.

2. **CLOB API** (vía `py_clob_client`, `https://clob.polymarket.com`)
   - Order book (`get_order_book`), `create_order` + `post_order` para BUY/SELL.
   - Balance/allowance para nuestra wallet (proxy).

3. **Positions**
   - **GET /positions** (Data API) — posiciones de nuestra wallet para caps (MAX_POSITION_SIZE_USD, MAX_MARKETS) y para decidir SELL.

4. **Redeem**
   - Relayer (gasless) y opcionalmente on-chain.

No usamos Gamma para el copy: solo Data API (activity + positions) + CLOB para ejecutar.

---

## API oficial de activity (referencia)

Documentación: [Polymarket – Get user activity](https://docs.polymarket.com/api-reference/core/get-user-activity).

| Parámetro      | Uso actual / mejora |
|----------------|----------------------|
| `user`         | ✅ Obligatorio. |
| `type`         | ✅ `TRADE`. |
| `limit`        | ✅ 0–500 (usamos ACTIVITY_LIMIT, ej. 200). |
| `offset`       | No usado; con `start` no hace falta paginar para “solo nuevos”. |
| `start`        | ✅ **Añadido**: desde 2º poll enviamos `start=last_ts+1` para pedir solo actividad más reciente. |
| `end`          | No usado; podría acotar ventana temporal si en el futuro quisiéramos. |
| `market`       | No usado; útil si solo copiamos mercados concretos. |
| `eventId`      | No usado. |
| `side`         | No usado; podríamos filtrar solo BUY o solo SELL en la request. |
| `sortBy`       | Por defecto TIMESTAMP. |
| `sortDirection`| Por defecto DESC (más recientes primero). |

Límites Data API (resumen): 1000 req/10 s global; /trades ~200/10 s. Con `start` reducimos payload y podemos mantener poll frecuente sin acercarnos al límite.

---

## Mejoras ya implementadas

- **Parámetro `start` en /activity**: en cada poll (salvo el primero) se llama con `since_ts=last_ts_by_user[user]` → `start=last_ts+1`. Menos datos por request y menos riesgo de topar límites.

---

## Mejoras posibles (sin cambiar de API)

1. **Filtrar por `side`**  
   Si en algún modo solo quisiéramos reaccionar a BUY o solo a SELL, pasar `side=BUY` o `side=SELL` en la URL y ahorrar filtrado en cliente.

2. **Ventana `end`**  
   Para backtests o estadísticas, acotar con `end=<now>` o una ventana fija; no crítico para el loop en vivo.

3. **Timeout y retries**  
   Ya hay `DATA_API_HTTP_TIMEOUT`; opcional: reintentos con backoff si la Data API devuelve 5xx o timeout.

4. **Ordenación explícita**  
   En la request: `sortBy=TIMESTAMP&sortDirection=DESC` (ya es el default) por si la API lo cambia en el futuro.

5. **Múltiples traders**  
   Sigue siendo una llamada por `user` en paralelo (`asyncio.gather`); con muchos traders, vigilar 200/10 s en /trades.

---

## ¿API distinta o más llamadas?

- **Solo CLOB**: el CLOB no expone “actividad de un usuario” (trades de otro wallet). Para copy necesitamos “qué ha comprado/vendido el trader”; eso solo está en Data API /activity (o en índice propio si alguien lo construye).
- **Gamma**: sirve para mercados/eventos, no para actividad por wallet. No sustituye a /activity.
- **WebSocket**: Polymarket tiene WS para libro de órdenes; no hay (público) para “stream de activity de un usuario”. El copy sigue siendo poll a /activity.
- **Conclusión**: para copy “como en el artículo” (seguir trades de un informed trader), la combinación correcta es **Data API (activity + positions) + CLOB (órdenes y libro)**. No hay API distinta que reemplace a la Data API para este flujo; sí se pueden mejorar las **mismas llamadas** (parámetros, timeouts, retries).

---

## Resumen de llamadas por ciclo

| Llamada              | Cuándo / cuántas                    |
|----------------------|-------------------------------------|
| GET /activity        | 1 por trader, en paralelo; con `start` desde 2º poll. |
| GET /positions       | 1 por ciclo (nuestra wallet).       |
| CLOB get_order_book  | 1 por BUY que decidimos colocar.    |
| CLOB post_order      | 1 por orden BUY/SELL.               |
| Balance/allowance    | 1 por ciclo (to_thread).            |

Si compartes el artículo concreto (o el flujo exacto que describe), se puede alinear aún más la lógica o la documentación con ese enfoque (por ejemplo filtros, ventana de tiempo o tipos de actividad).
