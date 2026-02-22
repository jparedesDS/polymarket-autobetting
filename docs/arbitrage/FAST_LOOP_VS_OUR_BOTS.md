# Fast Loop (OpenClaw/Simmer) vs nuestros bots

**Contexto:** Existe un enfoque "fast loop" para mercados **Bitcoin Up or Down 5–15 min** en Polymarket: el bot ve el precio real (CEX) más rápido que Polymarket, entra en una ventana de ~5 ms antes de que el book de Polymarket se actualice. Repos de referencia: *Automate-Polymarket-bot-BTC-5-15-min* (GitHub), despliegue en Railway, uso de OpenClaw/Simmer (Clawhub). **Nosotros no usamos Clawdbot ni OpenClaw**, pero hay ideas reutilizables.

---

## Diferencia de estrategia

| Aspecto | Fast loop (CEX → Polymarket) | Nuestro arb_bot | Nuestro place_45_5m |
|--------|------------------------------|------------------|----------------------|
| **Señal** | Precio en tiempo real de CEX (Binance, etc.) | Precio solo en Polymarket (YES+NO ≠ 1) | Mercados 5m/15m BTC (y similares), Kelly/bail |
| **Ventaja** | Latencia: reaccionar antes de que Polymarket actualice | Ineficiencia de precios dentro del mismo mercado | Estrategia direccional + gestión de riesgo |
| **Tipo** | Arbitraje de **información/velocidad** | Arbitraje **intra-market** (par mal valorado) | Trading direccional con bail y límites |
| **Validación típica** | Momentum CEX ✔, Divergencia ✔, Fee-adjusted edge ✔, Tiempo restante ✔ | Umbral \|1−(yes+no)\| + fees | Kelly, bail price, fill model |

El fast loop **no sustituye** a arb_bot ni a place_45_5m: es otra fuente de edge (precio externo más rápido).

---

## Qué nos puede servir (sin Clawdbot)

1. **Checklist de validación antes de operar**  
   En los logs del fast loop se ve: Momentum threshold ✔, Divergence threshold ✔, **Fee-adjusted edge ✔**, Time remaining ✔.  
   Nosotros ya tenemos “fee-adjusted” en el diseño (ARB_THRESHOLD + ARB_FEE_ESTIMATE). Podemos hacer explícito en arb_bot un bloque “Strategy validation” en log (umbral ✔, fee ✔, liquidez ✔, tiempo restante si aplica).

2. **arb_bot excluye Bitcoin/crypto**  
   Nuestro **place_45_5m** ya opera en esos mercados. El fast loop confirma que son mercados muy activos. Para **arb_bot** podemos añadir (opcional) filtro por slug o tag tipo “btc-updown” / “eth-updown” si queremos excluirlos: `ARB_EXCLUDE_BITCOIN=true` por defecto. place_45_5m opera en BTC/ETH 5m; arb_bot se centra en política, deportes, clima, etc.

3. **Despliegue 24/7 (Railway u otro)**  
   Igual que ellos usan Railway: repo en GitHub → “Create a room” con el repo → variables de entorno (API keys, POLYMARKET_*, ARB_*) → deploy. Podemos documentar en el repo los pasos para desplegar **arb_bot** o **place_45_5m** en Railway (o en un VPS) para que corra cada N minutos o en loop continuo.

4. **Formato de log legible**  
   Ejemplo de ellos: “Buy YES $12.00 | Avg Fill: $0.41 | Shares: … | Venue: Polymarket | Source: fastloop” y un resumen “Strategy Validation: …”. Podemos estandarizar mensajes de arb_bot (y en futuro de 5m) para que incluyan: mercado, lado, tamaño, precio, “ARB validation: threshold ✔ fee ✔” (o similar).

5. **Frecuencia de escaneo**  
   Ellos escanean “cada 5 mins”. Nosotros en arb_bot tenemos ARB_SCAN_INTERVAL_SECONDS (ej. 10 s). Para un posible **módulo futuro** tipo “CEX vs Polymarket” (sin OpenClaw), un cron cada 1–5 min podría ser suficiente si solo usamos precios REST; la ventana de 5 ms explotable requiere infraestructura de baja latencia que no tenemos por ahora.

---

## Posible extensión futura (sin OpenClaw)

Si en el futuro quisiéramos algo **tipo fast loop** con nuestro propio código:

- **Fuente de precio:** API REST (o WebSocket) de un CEX (Binance, etc.) para BTC/ETH.
- **Comparar:** precio CEX vs mid/best ask del mercado Polymarket “Bitcoin Up or Down 5m” correspondiente.
- **Condición:** si la divergencia (CEX vs Polymarket) supera un umbral **y** el edge es positivo tras fees, considerar entrada (con límite de tamaño y riesgo).
- **Implementación:** script nuevo (ej. `scripts/bots/cex_divergence_5m.py`) que use los mismos mercados 5m que place_45_5m (Gamma/CLOB), sin tocar place_45_5m. Requeriría definir umbrales, cooldowns y backtest antes de ejecución real.

No es prioritario para el arb_bot actual (que es intra-market puro).

---

## Resumen

- **Fast loop** = arbitraje por **velocidad/información** (CEX más rápido que Polymarket).  
- **arb_bot** = arbitraje **intra-market** (YES+NO ≠ 1).  
- **place_45_5m** = trading **direccional** en 5m con Kelly y bail.

Sin Clawdbot hemos: mejorado logs con validación explícita ("Strategy validation: threshold ✔ fee ✔ liquidity ✔"), **excluido Bitcoin/crypto del arb_bot** (ARB_EXCLUDE_BITCOIN), documentado despliegue en Railway (`docs/DEPLOY_RAILWAY.md`) y dejado abierta una posible extensión CEX vs Polymarket en el futuro.
