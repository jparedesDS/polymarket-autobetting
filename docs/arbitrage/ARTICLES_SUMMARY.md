# Resumen de artículos — Bot arbitraje Polymarket

## Fuentes

- **ARTICLE 1:** The math behind Polymarket bots (theory to execution). Papers: arxiv 2508.03474, 2601.01706, 1606.02825, 2306.16422. APIs: docs.polymarket.com
- **ARTICLE 2:** Trader ~$30k/mes en weather markets (baja competencia). Wallet: `0x594edb9112f526fa6a80b8f858a6379c8a2c1c11`. Fórmula: Buy YES si P_model > P_market + T, Buy NO si P_model < P_market − T (comprar par cuando YES+NO < 1).
- **TWEET 1:** Bots que abusan de asincronía off-chain/on-chain (orden grande → cancela). **No hacer:** manipulación de precios; solo arbitraje legítimo (YES+NO≠1, sin spoofing).

---

## APIs Polymarket (no tocar 5m/Telegram)

| API | URL | Uso |
|-----|-----|-----|
| **Gamma** | https://gamma-api.polymarket.com | Mercados, eventos, listados (`/events`, `/markets`) |
| **Data** | https://data-api.polymarket.com | Posiciones, actividad, trades (`/positions`, `/activity`) |
| **CLOB** | https://clob.polymarket.com | Orderbook, precios, **ejecución** (orden placement/cancel) |

---

## Tipos de arbitraje (Article 1)

1. **Intra-market:** YES + NO ≠ 1. Si suma < 1 → comprar ambos (compras $1 por menos). Si suma > 1 → short lado sobrevalorado. **Umbral:** >2% + fees.
2. **Inter-market:** Eventos relacionados mal valorados entre sí.
3. **Cross-platform:** Mismo evento en otra plataforma (Kalshi, Manifold) con 2–4% desviación.
4. **Multi-condition / combinatorial:** Mercados con múltiples condiciones; programación entera (PuLP) para restricciones no-arb.
5. **Semantic:** Mercados con solapamiento semántico; NLP/LLM para alinear descripciones.

---

## Reglas prácticas (Article 1 + gráficos)

- **Pequeña ventaja, alta frecuencia.** Comprar cuando YES+NO < 1 (descuento) y ejecutar rápido.
- **Fees:** Polygon 0.5–1%; incluirlos siempre en el umbral (ej. actuar solo si desviación > 2% + fees).
- **Liquidez:** Concentrada en pocas condiciones (top 1–2 rank ≈ 50–75% liquidez). Priorizar condiciones con liquidez.
- **Política y deportes** dominan volumen; más volumen → más oportunidades de desajuste.
- **Multi-condition** puede superar a single-condition en márgenes; política domina en multi-condition.
- **Orden:** Usar **limit orders** (no market) para controlar slippage. Tamaño de ejecución importa (profit cap ~$100 con poca liquidez).
- **Riesgo:** <1% capital por trade; parar si drawdown diario >5%.
- **Backtest:** Subgraph / datos históricos antes de ejecutar en vivo.
- **Asyncio** para escaneo rápido; consultar cada ~10 s; ventanas de arbitraje cortas.

---

## Estrategia tipo Article 2 (weather / baja liquidez)

- Mercados con **poca competencia** y **spread** (YES + NO < 1 por liquidez baja).
- Comprar **par** (YES y NO) cuando el par está por debajo de $1.
- Beneficio real = ganancia en el lado ganador − pérdida en el perdedor; el “profit” bruto de un lado puede ser engañoso (ej. +$6k YES, −$6k NO → ~$100 neto).

---

## Ética (Tweet 1)

- **No** colocar órdenes grandes para mover precio y cancelar (spoofing). Polymarket ha reconocido esa vulnerabilidad y no resuelve por precios artificiales.
- **Sí** arbitraje legítimo: detectar YES+NO≠1 y ejecutar compra de ambos lados con órdenes limit reales.

---

## Stack recomendado (Article 1)

- Python 3.12+, requests, web3, pandas, asyncio; opcional torch para ML.
- Gamma para listados; CLOB para orderbook y órdenes; Data para historial/backtest.
- PuLP para combinatorial; transformers/HuggingFace para semántica si se extiende.

---

## Detección intra-market (implementación inicial)

1. Listar mercados activos (Gamma `/events` o `/markets`).
2. Por cada mercado binario, obtener orderbook o mid/VWAP para YES y NO (CLOB).
3. Si `|(price_yes + price_no) − 1| > threshold` (ej. 0.02 + fees) → oportunidad.
4. Si suma < 1: comprar YES y NO (tamaño limitado por liquidez y riesgo).
5. Registrar en SQLite o log para backtest; luego ejecutar con CLOB (firmar con Web3).

---

## Papers referenciados

- Arbitrage in Prediction Markets (Polymarket data): https://arxiv.org/pdf/2508.03474
- Semantic Non-Fungibility: https://arxiv.org/pdf/2601.01706
- Arbitrage-Free Combinatorial Market Making: https://arxiv.org/pdf/1606.02825
- Neural Networks for Static Arbitrage: https://arxiv.org/pdf/2306.16422
