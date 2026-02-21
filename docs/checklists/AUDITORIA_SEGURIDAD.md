# Auditoría de seguridad — poly-autobetting

**Fecha:** 2025  
**Alcance:** Código local del proyecto (scripts + src). No se auditaron dependencias pip.

---

## 1. ¿Hay desvío de fondos a otras wallets?

**No.** Revisión realizada:

- **Direcciones fijas en el código:** Solo aparecen direcciones de **contratos oficiales** de Polymarket/Polygon:
  - `CTF_ADDRESS = 0x4D97DCd97eC945f40cF65F87097ACe5EA0476045` → CTF de Polymarket en Polygon (documentado).
  - `USDC_ADDRESS = 0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174` → USDC.e en Polygon (colateral usado por Polymarket).
  - `NEG_RISK_ADAPTER = 0xd91E80cF2E7be2e162c6513ceD06f1dD0dA35296` → NegRiskAdapter oficial de Polymarket (auditado por ChainSecurity/OpenZeppelin).
- **Uso de `to=` en transacciones:** La única transacción construida en código es `SafeTransaction(to=target, ...)` donde `target` es siempre uno de esos contratos (CTF o NegRiskAdapter). Esa llamada es para **redimir** posiciones (reclamar USDC al resolverse el mercado); el destino del USDC es la lógica del contrato, que acredita a tu propia wallet.
- No hay ninguna dirección de wallet EOA (cuenta de usuario) hardcodeada ni transferencias a cuentas ajenas.

**Conclusión:** No existe lógica que envíe fondos a una wallet distinta a la tuya; los contratos son los oficiales de Polymarket.

---

## 2. ¿La clave privada se envía a sitios no deseados?

**No.** Revisión realizada:

- La clave privada **solo** se lee de `os.environ["POLYMARKET_PRIVATE_KEY"]` y se pasa a:
  - `ClobClient` (py-clob-client) → se usa **en local** para firmar órdenes; lo que se envía a Polymarket son órdenes **ya firmadas**.
  - `RelayClient` (py-builder-relayer-client) → mismo patrón: firma en local, se envía la transacción firmada al relayer oficial.
- No hay `requests`, `httpx.post` ni ningún otro envío que mande la clave (ni el `.env`) a URLs propias del proyecto. Las únicas URLs usadas son:
  - `https://gamma-api.polymarket.com` (API pública de mercados).
  - `https://clob.polymarket.com` (CLOB oficial).
  - `https://relayer-v2.polymarket.com` (relayer oficial).
  - `wss://ws-subscriptions-clob.polymarket.com/ws/market` (WebSocket oficial del order book).
- El WebSocket solo envía mensajes de suscripción (`assets_ids`, `type: "market"`); no se envía ninguna credencial.

**Conclusión:** La clave privada no se exfiltra; solo se usa en tu máquina para firmar; lo que sale por red son datos públicos o órdenes/transacciones firmadas hacia servicios oficiales de Polymarket.

---

## 3. Código peligroso (eval, exec, carga remota)

**No encontrado.** No se usa `eval`, `exec`, `__import__` dinámico de cadenas, ni apertura de `.env` para enviarlo por red. El único `import` “tardío” es `import websockets` dentro de una función (librería estándar de WebSocket).

---

## 4. Resumen de blindaje de seguridad

| Aspecto                         | Estado |
|---------------------------------|--------|
| Desvío a otras wallets          | No hay; solo contratos oficiales. |
| Fuga de clave privada           | No; solo uso local para firmar.  |
| Destinos de red                 | Solo dominios Polymarket oficiales. |
| Direcciones de contratos        | Coinciden con CTF, USDC.e y NegRiskAdapter documentados. |
| .env en control de versiones    | Excluido en `.gitignore`. |

---

## 5. Recomendaciones adicionales

- **Dependencias:** El proyecto no ha sido auditado en profundidad; las librerías `py-clob-client`, `py-builder-relayer-client`, `web3`, etc. son de terceros. Conviene instalarlas desde PyPI oficial y revisar versiones conocidas.
- **Clave privada:** No compartas el `.env` ni la clave; si ya la expusiste en algún sitio, considera rotar a una nueva wallet y actualizar Polymarket y el `.env`.
- **Uso del relayer:** El relayer (`relayer-v2.polymarket.com`) es el servicio oficial para “gasless” redeems; la confianza es la misma que al usar la web de Polymarket para reclamar.

En el estado actual del código revisado, **no está comprometido** en el sentido de desvío de fondos ni de envío de la clave privada a terceros; las operaciones van a contratos y servicios oficiales de Polymarket.
