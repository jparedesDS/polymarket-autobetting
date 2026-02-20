# Redeem gasless y relayer — ¿funciona o es fallo nuestro?

## Respuesta corta

**El redeem sí funciona.** Cuando ves **429** o "Not possible yet, will retry" no es un bug del código: es el **relayer de Polymarket** aplicando límites de uso. Nuestra implementación sigue la [documentación oficial](https://docs.polymarket.com/developers/builders/relayer-client) (CTF `redeemPositions`, mismo contrato, misma firma).

---

## ¿1 tx por cada “llamada” o solo cuando recuperas?

**Solo cuando recuperas lo apostado en un mercado cerrado.** No se gasta tx por “revisar”.

- El bot **revisa** cada X segundos (o cada ciclo): para cada mercado en `past_markets` hace `get_market_info` y `check_token_balance`. Eso son **solo llamadas a la API**, no al relayer.
- Solo cuando un mercado está **cerrado** y tienes **balance** (shares ganadoras) se llama a `redeem_market(relayer, conditionId, ...)`, que hace **una** `relayer.execute([tx])` → **1 transacción on-chain**.
- Si en una pasada no hay ningún mercado cerrado con balance, **no se envía ninguna tx**. Si hay 3 mercados listos para redimir, se envían **3 tx** (una por mercado/conditionId).

Resumen: **1 tx = 1 envío al relayer** (una reclamación por mercado). Revisar cada 5 s o cada 60 s no cambia el número de tx; solo cuándo las envías.

**¿Cuentan las tx que fallan?** Sí. El límite del relayer (p. ej. 100/día) suele contar **cada petición enviada** (`relayer.execute`), no solo las que acaban en “dinero recibido”. Si envías 3 redeems y 2 fallan on-chain (FAILED, timeout, etc.), igualmente has usado **3** del cupo. Por eso conviene evitar rachas de muchos redeems seguidos y vigilar errores para no gastar tx en reintentos inútiles.

---

## Qué hace nuestro código

1. **Relayer:** `https://relayer-v2.polymarket.com` (oficial).
2. **Credenciales:** Builder API (POLYMARKET_BUILDER_API_KEY, _SECRET, _PASSPHRASE) para firmar peticiones.
3. **Llamada:** Construimos la transacción `redeemPositions(collateralToken, parentCollectionId, conditionId, indexSets)` como en la doc (CTF o NegRisk Adapter según el mercado) y la enviamos con `relayer.execute([tx], "Redeem positions")`.
4. **Estados:** Esperamos hasta `CONFIRMED` (éxito), `FAILED`/`INVALID` (fallo on-chain) o timeout (~60 s).

Si el relayer **acepta** la petición, devuelve un `transaction_id` y luego la tx se confirma on-chain. Cuando falla antes de enviar, suele ser por límites.

---

## Por qué aparece 429 ("Not possible yet, will retry")

Según la documentación de Polymarket:

### 1. Límite por minuto (relayer)

- **RELAYER `/submit`: 25 requests / 1 minute**  
  Si enviamos más de 25 peticiones al relayer en un minuto (redeems, approves, etc.), nos pueden responder con **rate limit** (p. ej. HTTP 429). No es error nuestro de lógica; es throttling del servicio.

### 2. Límite diario por tier de Builder

- **Unverified:** 100 transacciones de relayer **por día**.
- **Verified:** 3.000/día.
- **Partner:** Ilimitado.

Si superas el cupo del día, el relayer puede rechazar o limitar (y devolver error/429).  
Ver: [Builder Tiers](https://docs.polymarket.com/developers/builders/builder-tiers).

### 3. Throttling en general

En [Rate Limits](https://docs.polymarket.com/quickstart/introduction/rate-limits) indican que cuando te pasas del límite, las peticiones se **retrasan/throttlean** en lugar de rechazarse siempre con 429; aun así, en picos de uso el relayer puede devolver 429.

---

## Conclusión

| Pregunta | Respuesta |
|----------|-----------|
| ¿El redeem está bien implementado? | Sí, según la doc oficial (contratos, parámetros, execute). |
| ¿429 es fallo nuestro? | No; es límite del relayer (por minuto o por día). |
| ¿Qué hacer? | Reducir frecuencia de redeems, no enviar muchos seguidos, y/o subir de tier (Verified) si necesitas más volumen. |

En el código ya tratamos 429 como "Not possible yet, will retry" y volvemos a intentar en el siguiente ciclo; cuando el relayer deje pasar la petición, el redeem se ejecutará con normalidad.

**Cambio automático a on-chain (place_45):** Si el relayer devuelve **429**, place_45 puede **intentar el redeem on-chain automáticamente** (pagas gas en POL). Así no tienes que ejecutar el script a mano. Se controla con `PLACE_45_AUTO_ONCHAIN_ON_429=true` (por defecto activado). Necesitas algo de POL en la wallet para gas.

**Guía práctica (variables .env y evitar 429):** [EVITAR_429_RELAYER.md](EVITAR_429_RELAYER.md).

---

## Si el redeem falla varias veces: retirar on-chain

Cuando el relayer da 429 o falla repetidamente y quieres **retirar el dinero a tu cartera**, puedes usar el script **redeem on-chain** (tú firmas y envías la tx; pagas gas en POL):

```bash
python scripts/redeem_manual_onchain.py --all
```

- **Requisitos:** POL en Polygon para gas (wallet de `POLYMARKET_PRIVATE_KEY`).
- **Qué hace:** Obtiene posiciones redimibles vía Data API y envía una tx por mercado (CTF o NegRisk según corresponda). No usa relayer.
- **Opciones:** `--all --mode normal` (solo CTF), `--all --mode neg_risk` (solo neg_risk), `--delay 3` (segundos entre cada tx).

place_45 sugiere este comando en el SESSION SUMMARY cuando hay redeems fallidos. Si tienes `PLACE_45_AUTO_ONCHAIN_ON_429=true` (por defecto), ante 429 intentará on-chain solo; si falla o lo tienes en `false`, ejecuta el script a mano.
