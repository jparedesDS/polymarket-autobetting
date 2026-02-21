# Post 500ms→0ms: valoración, lógica, cuellos de botella y optimizaciones

Tras la eliminación del delay de 500ms para órdenes taker (Polymarket feb 2026), este documento resume si el comportamiento actual es bueno o malo para nuestro bot, revisa la lógica crítica, los cuellos de botella y posibles optimizaciones.

---

## 1. ¿Es bueno o malo para nosotros?

### Resumen: **neutral a bueno**

| Aspecto | Impacto 500ms→0ms | Nuestro caso |
|---------|-------------------|--------------|
| **Somos makers** (límite 0.45 al abrir) | No dependemos del buffer para cancelar antes de un taker. No hacemos cancel/replace continuo. | ✅ Sin cambio negativo. |
| **Bail = nos volvemos taker** (SELL al bid) | La orden de venta se ejecuta **inmediata** en lugar de esperar 500ms. | ✅ **Bueno**: salimos antes, el bid no nos desaparece tanto. |
| **Adverse selection** (artículo) | Afecta a makers que actualizan quotes constantemente; si su cancel tarda >200ms, les cruzan. | ✅ No aplica: colocamos una vez y mantenemos. |

Conclusión: el cambio 500ms→0ms **no nos perjudica** y **beneficia al bail** (venta más rápida). Lo que sí nos afecta son los **fees dinámicos** y **feeRateBps** obligatorio, ya cubiertos en la implementación actual.

---

## 2. Lógica crítica revisada (post-implementación)

### 2.1 Señales de bail (orden de ventaja temporal)

1. **[BAIL-BTC]** RTDS: precio BTC se mueve ≥BAIL_BTC_PCT% contra nuestra posición (solo una pierna llena).  
   → Ventaja: adelantamos al libro CLOB.  
2. **[BAIL-OUT]** CLOB: ask del lado ganador ≥ BAIL_PRICE (0.68).  
   → Usamos **WS best_bid_ask** (no REST), sin latencia extra de libro.

Ambas señales están bien alineadas con un mundo 0ms: reaccionamos con datos en tiempo real (RTDS + WS).

### 2.2 Camino de ejecución del bail

```
check_bail_out
  → balances UP/DN en paralelo (asyncio.gather)
  → si single-leg + (BTC bail o CLOB bail):
       _do_bail:
         ws_bid = ws_feed.get_best_bid(token)   # 0ms, caché WS
         asyncio.gather(
           cancel_market_orders(client, {up_token, dn_token}),
           sell_at_bid(client, token, bal, side, ws_bid=ws_bid),
         )
```

- **Cancel y venta en paralelo**: no esperamos a cancelar para vender; enviamos ambos a la vez. Óptimo para no perder el bid.
- **Precio de venta**: si `ws_bid` está disponible, **no** se llama a `get_order_book` (REST), ahorrando ~200ms. Fallback a REST solo si WS no tiene bid.

Lógica correcta para minimizar latencia en el mundo 0ms.

### 2.3 Fee en bail

- `get_fee_rate_bps(token_id, client)` con **caché 2 min**: en la misma ventana 5m suele estar en caché tras el BUY, así que en el bail el coste es ~0ms si ya se consultó.
- Primera vez en un token (ej. primer bail del día): 1 GET ~50–200ms. Aceptable para un evento no tan frecuente.

---

## 3. Cuellos de botella (orden aproximado de impacto)

| # | Cuello | Latencia aprox. | Frecuencia | Mitigación actual |
|---|--------|------------------|------------|-------------------|
| 1 | **get_orders** (cancel) | 100–300ms | Cada bail | En paralelo con sell; no bloquea la venta. |
| 2 | **cancel_orders** | 50–150ms | Cada bail | Idem. |
| 3 | **create_order + post_order** (venta) | 100–250ms | Cada bail | En to_thread; corre en paralelo con cancel. |
| 4 | **get_fee_rate_bps** (cache miss) | 50–200ms | Solo primera vez por token | Caché 2 min; en 5m suele estar en caché. |
| 5 | **check_token_balance** (UP+DN) | 2× ~50–150ms en paralelo | Cada ciclo bail check | Aceptable; necesario para saber single-leg. |

El cuello “duro” es la **suma de cancel + sell** (ambos en paralelo, así que el tiempo total es el máximo de los dos, no la suma). Lo que más puede doler es si **get_orders** es muy lento (p. ej. >300ms): la venta ya se habría enviado, pero el cancel llegaría tarde. En la práctica, con 0ms taker, lo importante es que la **venta** salga pronto; eso ya está optimizado (ws_bid, gather con cancel).

### Mejoras aplicadas (conexiones API y pata única)

- **Pre-fetch de fee**: antes de colocar UP y DN se obtienen `fee_up` y `fee_dn` en paralelo (`asyncio.to_thread`). Así ninguna pata falla por timeout/error de la API de fee.
- **place_order(fee_bps=...)**: parámetro opcional; si se pasa, no se llama a `get_fee_rate_bps` dentro, evitando fallos en una sola pata.
- **get_fee_rate_bps**: timeout 3 s y hasta 3 intentos en timeout/5xx/ConnectError.
- **get_market_info (Gamma)**: 3 intentos y espera 1s/2s entre reintentos; captura ConnectError.
- **cancel_market_orders**: 1 reintento en timeout/connection/429 para no dejar one-sided cuando el retry de la segunda pata falla.

**Por qué a veces solo una rama:** si una de las dos `place_order` falla por red/429/timeout, el bot hace un retry de la pata fallida; si falla, cancela la orden que sí se colocó. Si cancel fallaba (red), podía quedar una orden. Con el retry de cancel se reduce. La causa habitual es fallo puntual de API/red; el pre-fetch de fee y los reintentos reducen la frecuencia.

### Posible mejora futura (no crítica)

- **Cancel más selectivo**: si guardáramos los `order_id` al colocar BUY UP/DN, en el bail podríamos llamar solo `cancel(order_id)` en lugar de `get_orders` + `cancel_orders`. Ahorraría 1 round-trip (get_orders). Requiere guardar estado por mercado.

---

## 4. Optimizaciones ya hechas (resumen)

- **WS para libro y precios**: best_ask/best_bid desde WS; no REST para el disparo del bail ni para el precio de venta cuando hay dato.
- **Cancel y sell en paralelo**: no secuencial.
- **Fee rate con caché**: 2 min TTL; menos llamadas y menos latencia en bail.
- **Balances UP/DN en paralelo** en check_bail_out.
- **feeRateBps** en todas las órdenes (BUY y SELL) para cumplir reglas 2026.

---

## 5. Pruebas

Suite de smoke tests en `tests/test_smoke.py`:

| Test | Qué comprueba |
|------|----------------|
| `test_fee_rate_bps_returns_int` | `get_fee_rate_bps` devuelve `int` ≥ 0 (token inexistente → 404 → 0). **Hace 1 GET real** a la API. |
| `test_fee_rate_cache_hit` | Segunda llamada con mismo token usa caché (mismo valor, key en caché). |
| `test_fee_rejection_hint` | Hint de fee cuando el mensaje contiene "fee"/"feerate"/"bps". |
| `test_bail_path_uses_gather_and_ws_bid` | En `place_45_5m.py`, `_do_bail` usa `gather` y `ws_bid`. |
| `test_sell_at_bid_accepts_ws_bid` | `sell_at_bid` tiene `ws_bid` y fallback `get_order_book`. |

Ejecución (desde la raíz del repo):

```bash
python -m pytest tests/test_smoke.py -v
```

o `python tests/test_smoke.py`. Los tests no requieren `.env` ni clave privada; el de fee hace una petición HTTP real (404).

---

## 6. Conclusión

- **Valoración**: el diseño actual es **adecuado** para el mundo 0ms: no dependemos del antiguo buffer, el bail se beneficia de la ejecución inmediata y la ruta crítica (venta al bid) está optimizada (WS + gather con cancel).
- **Lógica**: señales de bail (BTC + CLOB) y camino de ejecución (cancel + sell en paralelo, ws_bid) son correctos.
- **Cuellos de botella**: acotados; el más relevante es la latencia de get_orders/cancel_orders, que no retrasa la venta por ir en paralelo.
- **Optimizaciones**: las principales ya están aplicadas; una mejora opcional sería cancel por `order_id` guardado para ahorrar un round-trip en bail.
