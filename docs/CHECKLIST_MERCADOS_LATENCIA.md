# Checklist: Mercados BTC 15m/5m y latencia

Resumen ejecutivo. Detalle en [MERCADOS_BTC_Y_LATENCIA.md](./MERCADOS_BTC_Y_LATENCIA.md).

---

## Mercados que usamos

| Mercado   | Script        | Slug               | Intervalo | Precio | Bail-out |
|-----------|---------------|--------------------|-----------|--------|----------|
| BTC 15m   | place_45.py   | btc-updown-15m-{ts} | 900 s     | 45c    | 72c      |
| BTC 5m    | place_45_5m.py| btc-updown-5m-{ts}  | 300 s     | 45c    | 72c      |

- Entrada: **limit BUY** → somos **maker**.
- Salida bail-out: **SELL al mejor bid** → somos **taker** (aquí aplican taker fees y latencia).

---

## Rumores 500ms / velocidad

- **Rumor:** Polymarket quitó un “speed bump” de 500ms para takers (sin anuncio).
- **Realidad:** Nunca estuvo documentado; no confirmable. Sí está confirmado: (1) taker fees en mercados cripto cortos, (2) latencia de cliente 500–700ms reportada en GitHub.
- **Qué hacer:** medir nuestra latencia (`post_order`), usar WebSocket para libro, revisar docs Polymarket de vez en cuando.

---

## Checklist de tareas

### Estudio / documentación
- [ ] Revisar repos oficiales Polymarket (clob-client, docs) por referencias a delay 500ms o speed bump.
- [ ] Script opcional: percentiles de movimiento BTC 5m/15m (velas Binance/API) para comparar con volatilidad actual.
- [ ] Definir fuente de precio “oficial” para estudios (Binance, CoinMetrics, etc.).

### Latencia y ejecución
- [ ] Medir latencia real: timestamp antes/después de `post_order`, registrar p50/p95.
- [ ] Mantener uso de WebSocket para best ask/bid; no depender de REST `/book` para decisiones en tiempo real.
- [ ] Valorar timeout/abort en `post_order` si la API/cliente lo permiten.

### Fees y estrategia
- [ ] Tener en cuenta taker fees en bail-out (SELL al bid); revisar si 72c sigue siendo umbral adecuado.
- [ ] Revisar periódicamente noticias Polymarket (fees, cambios en mercados cripto).

### Operativa
- [ ] Opcional: log “order sent / order confirmed” para análisis de latencia.
- [ ] Alertas si muchas órdenes fallan o tardan >1s.

---

## Referencia rápida

- Detalle: [MERCADOS_BTC_Y_LATENCIA.md](./MERCADOS_BTC_Y_LATENCIA.md)
- Código: `scripts/place_45.py`, `scripts/place_45_5m.py`, `src/bot/ws_book_feed.py`
- GitHub: Polymarket/clob-client #244, py-clob-client #180
