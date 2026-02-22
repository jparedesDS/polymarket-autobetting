# Polymarket 2026: nuevas reglas y estrategia maker vs taker

Resumen del artículo “Polymarket silently nuked the 500ms delay” y cómo encaja con nuestro bot actual.

---

## Qué cambió (feb/ene 2026)

1. **500 ms taker delay eliminado (18 feb 2026)**  
   Las órdenes taker se ejecutan al instante. Los makers ya no tienen ese colchón para cancelar quotes obsoletos.

2. **Taker fees dinámicos en crypto (5m y 15m)**  
   Fórmula: `fee = C × 0.25 × (p × (1-p))²`  
   Máx ~1,56% a 50c; baja hacia los extremos.  
   Incluir **feeRateBps** en la firma es obligatorio en estos mercados.

3. **Nueva meta del artículo: ser maker, no taker**  
   - Makers: 0 fees, rebates en USDC.  
   - Sin 500 ms, las quotes maker se llenan más rápido.  
   - Estrategia 5m que describe: a **T-10 s** del cierre, dirección BTC ~85% clara → colocar **maker** en el lado ganador a 90–95¢ → beneficio por resolución + rebates.

---

## Nuestro bot actual: taker, no maker

| Aspecto | Artículo (maker 2026) | Nuestro bot (place_45 / place_45_5m) |
|--------|------------------------|--------------------------------------|
| Rol | Maker: poner liquidez, cobrar rebates | **Taker**: compramos a 45¢ (limit buy), nos cruzan los makers |
| Timing | T-10 s, lado ganador a 90–95¢ | Entrada al inicio de ventana, 45¢ UP + 45¢ DOWN |
| Objetivo | Rebates + spread + ventaja de precio externo | Par 45c: hold to resolution (o bail si un lado no llena) |
| Cancel/replace | Loop &lt;100 ms, cancelar quotes obsoletas | No hay loop cancel/replace; órdenes limit a 45¢ |
| Fee | 0 (maker) | Pagamos taker fee ~1,53% a 45¢ |

Es decir: **nuestra estrategia es taker (par 45c, mantener a resolución)**. El artículo describe una estrategia **maker** (T-10 s, lado ganador, rebates). Son enfoques distintos, no una actualización menor del mismo bot.

---

## Lo que ya hacemos bien (compatible con las nuevas reglas)

- **feeRateBps en la firma**  
  Consultamos `get_fee_rate_bps(token_id)` y pasamos `fee_rate_bps` al crear la orden. Sin esto, la CLOB rechaza en mercados con fee.

- **WebSocket para el libro**  
  Usamos **WSBookFeed** (orderbook por WS), no polling REST del book. Coherente con “WebSocket, not REST”.

- **Fee dinámico, no hardcodeado**  
  Llamamos al endpoint de fee (o al client) antes de ordenar; cache corta (2 min) por token.

- **Slug 5m determinista**  
  Usamos ventanas de 300 s y slug `btc-updown-5m-{ts}`; el “no API lookup needed” para el slug ya lo tenemos con `next_market_timestamps` y el prefijo.

Todo esto evita que el bot “se rompa” con el fin del delay y con los fees; no nos convierte en makers.

---

## Lo que no hacemos (y no es necesario para la estrategia actual)

- **Cancel/replace loop &lt;100 ms**  
  Necesario si pones quotes maker que hay que actualizar según precio externo. Nosotros no ponemos esas quotes; no aplica.

- **Maker a T-10 s en el lado ganador a 90–95¢**  
  Eso es otra estrategia (maker, un solo lado, casi al cierre). Nosotros vamos por par 45c desde el inicio.

- **Binance WS como fuente de precio para pricing**  
  Tenemos feed BTC (ej. WSBtcPriceFeed) para triggers de bail, no para un engine de pricing maker.

- **Rebates USDC**  
  Los cobran quienes dan liquidez (makers). Nosotros tomamos liquidez, así que no aplica.

---

## ¿Debemos cambiar a maker?

- **Si queréis seguir con par 45c (taker):**  
  El bot ya está alineado con las reglas nuevas (fee, WS, no depender del 500 ms). Podéis seguir optimizando fill, Kelly, redeem, etc.

- **Si queréis explorar la estrategia maker del artículo:**  
  Implicaría un flujo distinto: feed de precio externo (ej. Binance WS), lógica “T-10 s + lado ganador”, **colocar órdenes maker** (que otros crucen), loop cancel/replace muy rápido, y posiblemente infra de baja latencia (VPS cerca del exchange). Eso sería un **segundo bot o modo**, no un parche al actual.

---

## Mejoras que cogemos para lo nuestro (taker par 45c)

Todo lo que del artículo y las reglas nuevas aplica a **nuestro** bot, ya está aplicado o es opcional así:

### ✅ Ya lo tenemos (no hace falta tocar)

| Mejora del artículo / reglas | En nuestro código |
|------------------------------|--------------------|
| **feeRateBps en la firma** | `get_fee_rate_bps` + `fee_rate_bps` en cada orden |
| **WebSocket, no REST, para el libro** | `WSBookFeed` para orderbook |
| **Fee dinámico (no hardcodear)** | GET fee por token, cache 2 min |
| **Backtest contra la curva de fee** | `backtest_kelly.py` con `poly_taker_fee_rate()` y modo taker |
| **Slug 5m determinista** | `next_market_timestamps` + `btc-updown-5m-{ts}` |
| **Pre-fetch fee en paralelo (UP + DN)** | `asyncio.to_thread(get_fee_rate_bps, ...)` para ambos tokens |

### 🔧 Opcionales recomendados

- **FEE_ADJUST_PCT** (desviación por fee): por defecto **0** (más seguro). Si quieres probar: **0.01** (1%); evita subir a 1.5% sin comprobar fill rate. Ver `docs/VELOCIDAD_APIS_Y_CONFIG.md`.
- **VPS cerca de Polymarket**: el artículo dice que en casa (wifi) la latencia puede ser 150 ms+ frente a &lt;5 ms en colo. Para nuestro taker no es obligatorio; si quieres que las órdenes a 45¢ se ejecuten un poco antes, un VPS puede ayudar. No es un cambio de código.

### ❌ Que no hagamos (ya lo cumplimos)

- No usar REST para el orderbook (usamos WS).
- No hardcodear fee rates (usamos endpoint/cache).
- No olvidar feeRateBps en la firma (lo llevamos en todas las órdenes).
- No dejar capital “colgado” en una sola pata sin lógica de bail (tenemos bail y retry one-sided).

### Resumen en una frase

Para nuestro bot taker (par 45c) **ya tenemos aplicadas las mejoras útiles** de las nuevas reglas; lo único opcional es probar `FEE_ADJUST_PCT=0.01` con cuidado y, si quieres menos latencia, considerar VPS.

---

## Resumen

- **Reglas 2026:** sin 500 ms, con taker fees y feeRateBps obligatorio.  
- **Nosotros:** taker (45c ambos lados, hold to resolution); ya cumplimos fee + WS + fee dinámico.  
- **Artículo:** describe estrategia maker (T-10 s, 90–95¢, rebates).  
- **Conclusión:** el bot actual puede seguir operando bajo las nuevas reglas; pasar a “maker como en el artículo” sería un diseño nuevo, no una corrección de lo que tenemos.
