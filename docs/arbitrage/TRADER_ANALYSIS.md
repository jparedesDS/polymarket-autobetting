# Análisis del trader (weather / arbitraje par)

## Wallet

- **Address:** `0x594edb9112f526fa6a80b8f858a6379c8a2c1c11`
- **Perfil:** https://polymarket.com/@0x594edB9112f526Fa6A80b8F858A6379C8A2c1C11-1762688003124

## Estrategia (Article 2)

- Opera en **weather markets** (baja competencia, spreads por baja liquidez).
- **Fórmula:**  
  - Buy YES si `P_model > P_market + T`  
  - Buy NO si `P_model < P_market − T`  
  En la práctica: compra **ambos lados** cuando el par está mal valorado (YES + NO < 1).
- No apuesta por “quién gana”; asegura que **el par cueste menos de $1** para que al resolver reciba $1 por par.

## Ejemplo de trade (Article 2)

- YES comprado a **$0.002**, NO a **$0.994** → spread **$0.004** (par < $1).
- Resultado: pierde NO (−$6,072), gana YES (+$6,172) → **beneficio neto ~$100**.
- El “profit” de +$6k en un lado es engañoso si no se resta el otro lado.

## Cómo analizarlo con el repo

Ejecutar (sin tocar bot 5m ni Telegram):

```bash
python scripts/tools/study_trader.py 0x594edb9112f526fa6a80b8f858a6379c8a2c1c11
```

Eso usa **Data API** (`/activity`, `/positions`) para:

- Volumen BUY/SELL, número de trades.
- Mercados con solo BUY vs mercados con BUY+SELL (hold to resolution vs venta).
- Desglose Yes/Up vs No/Down.
- Este mes: USD por mercado (útil para calibrar tamaño por mercado).

## Conclusiones para nuestro bot

1. **Par binario:** Enfocarse en detectar `price_yes + price_no < 1` (o > 1 para short) y ejecutar **ambos lados** con límite de tamaño.
2. **Mercados:** Empezar por activos y con liquidez (Gamma + CLOB); luego opcional filtrar por tema (weather, política, etc.) como hace este trader.
3. **P&L:** Siempre contar **beneficio neto** (ganancia en un lado − pérdida en el otro), no solo el lado ganador.
4. **Competencia:** En nichos (weather) hay menos bots; en política/deportes hay más volumen pero más competencia.
