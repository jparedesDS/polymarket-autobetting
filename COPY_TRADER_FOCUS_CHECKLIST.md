# Checklist: Copy-trader centrado en BUY/SELL rapido (poly-autobetting)

**Objetivo:** Captar BUY y SELL del trader lo mas rapido posible. Redeem/cierre: decidir si lo hace copy_trader o place_45 sin obstruirse.

---

## Si el programa crashea: por donde ibas

1. Abre este archivo y la seccion **CHECKLIST DE TAREAS** mas abajo.
2. Marca el ultimo item completado.
3. Sigue por el siguiente. No modificar place_45.py ni place_45_5m.py.

---

## Analisis: Redeem y place_45

| Pregunta | Respuesta |
|----------|-----------|
| Que mercados redime place_45? | Solo BTC 15m: `past_markets` con slug `btc-updown-15m-{ts}`. Obtiene mercados por Gamma API y redime por conditionId. |
| Que redime copy_trader? | Cualquier posicion nuestra con `redeemable=true` o mercado cerrado (positions API). Incluye mercados copiados (weather, etc.). |
| Se obstruyen? | No. place_45 solo toca BTC 15m. copy_trader redime todas nuestras posiciones (incluidas las copiadas). Los BTC 15m los crea place_45; las copiadas las crea copy_trader. Si en la misma wallet hubiera ambos, copy_trader podria redimir tambien un BTC 15m ya cerrado (redundante, no danina). |
| Recomendacion | Dejar redeem en copy_trader para posiciones copiadas (cierre/ganador ~1$). place_45 sigue redimiendo solo sus BTC 15m. No desactivar redeem en copy_trader si solo copias (no usas place_45 para esos mercados). |

**Conclusion:** Nuestro bot (copy_trader) = BUY + SELL lo mas rapido posible; cuando el trader espera al cierre, nosotros tambien tenemos la posicion y cuando este resuelta la redimimos en copy_trader. place_45 no interviene en mercados copiados.

---

## Velocidad: cuanto tardamos nosotros vs el trader

| Concepto | Detalle |
|----------|---------|
| El trader | Ejecuta en tiempo real (on-chain). Latencia 0 desde su lado. |
| Nosotros | 1) Data API indexa el trade (segundos). 2) Nosotros hacemos poll cada FETCH_INTERVAL (ej. 0.2s). 3) En el siguiente ciclo enviamos BUY/SELL al CLOB. |
| Latencia total estimada | API propagation (1-5s?) + hasta 1 ciclo de poll (0.2s) + tiempo de nuestra orden. Para copia "casi exacta" el cuello de botella es la API: no podemos ser mas rapidos que cuando la API nos devuelve el trade. |
| Es suficientemente rapido? | Para mercados de prediccion (minutos/horas hasta cierre), 1-5s de retraso suele ser aceptable. No somos HFT; el objetivo es replicar la decision (BUY/SELL) lo antes posible tras detectarla. |
| Mejoras aplicadas | FETCH_INTERVAL por defecto 0.2s; procesar SELL antes que BUY en el mismo batch; un solo trader = menos peticiones. |

---

## CHECKLIST DE TAREAS (marcar al completar)

- [x] Reducir FETCH_INTERVAL por defecto a 0.2s (o 0.15s) en copy_trader
- [x] En cada ciclo: ordenar trades nuevos y procesar SELL antes que BUY (mismo usuario)
- [x] Aumentar ACTIVITY limit a 200 si un solo trader (mas trades por request)
- [x] Documentar en copy_trader docstring: enfoque BUY/SELL rapido; redeem para cierre
- [x] Dejar REDEEM en copy_trader activo (redeem de nuestras posiciones copiadas)
- [x] Verificar que place_45 no se modifica; solo copy_trader cambia
- [x] Actualizar .env.example con COPY_TRADER_FETCH_INTERVAL=0.2 y comentario latencia

---

## Ideas generales

1. **Un solo trader:** Si solo copias a 0x594e...1c11, usar una sola address en COPY_TRADER_USER_ADDRESSES. Menos polling = mas ciclos por segundo para ese trader.
2. **Redeem:** Mantenerlo en copy_trader cada REDEEM_INTERVAL_SECONDS (ej. 30s). No compite con place_45 (mercados distintos).
3. **Rate limit:** Si la API devuelve 429, subir un poco FETCH_INTERVAL (ej. 0.3s).
4. **Log de latencia (opcional):** Guardar timestamp del trade (del API) y timestamp nuestro al enviar orden; diferencia = latencia detectada. Se puede anadir luego.
