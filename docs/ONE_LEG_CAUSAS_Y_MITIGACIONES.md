# One-legs: causas reales, desincronización y cómo mitigar

Documento para entender **por qué se forman one-legs** (solo una rama UP o DN llena), si hay desinc, y qué hace el bot para evitarlos o limitar el daño.

---

## 1. Qué es un one-leg

- **Par completo (2/2):** tenemos X shares UP y X shares DN → posición cubierta; da igual quién gane.
- **One-leg (1/2):** solo una rama tiene posición (ej. 15 UP y 0 DN). Estás apostando dirección; si el mercado va contra ti, pierdes.

El bot **siempre intenta** colocar las dos ramas (UP y DN) al mismo precio (0.45) y mismo tamaño. El one-leg aparece cuando **solo una se ejecuta** (o una se coloca y la otra falla).

---

## 2. Causas reales (por qué se forma un one-leg)

### A) Fallo al **colocar** la segunda orden (API / red)

- La primera orden (ej. UP) se coloca bien; la segunda (DN) **falla** por:
  - **429** (rate limit CLOB)
  - **Timeout** o error de red
  - **Allowance / balance** (menos frecuente si el bot está bien configurado)
- **Desinc aquí:** no es desinc del libro; es que nuestra segunda petición nunca llega o el CLOB la rechaza. Entre la primera y la segunda orden hay un delay (ej. 1.5 s); en ese tiempo podemos recibir 429 si hemos hecho muchas peticiones.

**Qué hace el bot:** retry de la 2ª pata; si sigue fallando, cancela la única orden colocada para no dejar one-sided por “error nuestro”.

### B) Ambas órdenes **colocadas**, pero solo una **se ejecuta** (fill)

Aquí la “desinc” y el diseño del mercado importan:

1. **No hay orden atómica**  
   Polymarket no tiene “compra UP+DN en un solo paso”. Son **dos órdenes limit** independientes. El matching engine las trata por separado. Alguien puede cruzar tu bid en UP antes de que tu DN esté en el libro, o al revés.

2. **Libro asimétrico (liquidez)**  
   - En un momento dado puede haber **mucho ask en UP** y **poco en DN** (o al revés).  
   - Tú pones UP @ 0.45 y DN @ 0.45. Si hay contrapartida que vende UP a 0.45, tu UP se llena; si no hay nadie vendiendo DN a 0.45, tu DN queda en el libro.  
   - Resultado: one-leg no porque “fallamos nosotros”, sino porque **solo un lado tenía liquidez a 0.45**.

3. **Precio se mueve entre la primera y la segunda orden**  
   - Colocas UP; esperas 2 s (ORDER_SIDES_DELAY); colocas DN.  
   - En esos 1.5 s el mercado puede pasar de 0.45/0.45 a 0.50/0.40 (o 0.40/0.50).  
   - Tu primera orden puede llenarse al 0.45; la segunda ya está “en el otro lado” del movimiento y nadie te vende a 0.45 → one-leg.

4. **Latencia / “desinc”**  
   - Nuestra visión del libro viene de **WebSocket** (o REST). Puede ir **unos milisegundos o segundos por detrás** del estado real del CLOB.  
   - Vemos “hay depth en ambos lados” y colocamos; cuando nuestra orden llega al matching engine, el libro ya cambió (alguien tomó liquidez, o el precio se movió).  
   - No podemos eliminar esta desinc sin infra de muy baja latencia (y aun así el CLOB no ofrece ejecución atómica UP+DN).

5. **Competencia**  
   - Otros bots o traders pueden cruzar **antes que nosotros** en un lado. Nuestra orden llega y ya no hay ask a 0.45 en ese lado.

**Resumen:** el one-leg por “solo una rama llena” suele ser combinación de: (i) liquidez asimétrica, (ii) no-atomicidad (dos órdenes separadas), (iii) movimiento de precio entre una y otra, (iv) latencia/desinc entre nuestra vista y el CLOB.

---

## 3. Qué hace el bot para evitarlos o limitar el daño

| Medida | Dónde | Efecto |
|--------|--------|--------|
| **Depth check** | Antes de colocar | Si un lado tiene mucha liquidez @≤0.45 y el otro casi ninguna, **no entra** (evita mercados muy asimétricos). |
| **Skip first market** | `SKIP_FIRST_MARKET` | No entra en el slot que “ya está en curso”; entra en el siguiente, más ordenado y a menudo más 50/50. |
| **Orden secuencial + delay** | `ORDER_SIDES_DELAY_SECONDS=2` | Coloca UP, espera 2 s, coloca DN. Reduce spam a la API (menos 429) y da margen; el inconveniente es que en 2 s el precio puede moverse. |
| **Retry + cancelación** | Si solo 1 orden se coloca (fallo API) | Reintenta la 2ª pata; si falla, **cancela la única** para no dejar one-sided por error nuestro. |
| **No abrir siguiente en 1/2** | Lógica en el loop | No abre otro mercado si hay uno con solo una rama llena; evita acumular one-legs. |
| **One-leg profit** | `ONE_LEG_PROFIT_MIN_BID` | Si detecta 1/2 y el bid del lado lleno ≥ 0.46, **vende** esa rama en profit y libera capital; no se queda apostando dirección. |
| **Filtro volatilidad** | `VOLATILITY_FILTER_PCT` | No entra si BTC se movió >X% en la ventana; menos entradas en picos donde el libro cambia rápido. |

Nada de esto **garantiza** 0 one-legs: el mercado es no atómico y la liquidez puede ser asimétrica. Lo que hace es **reducir probabilidad** y **limitar el daño** cuando ocurren.

---

## 4. Desinc: resumen

- **Sí hay “desinc”** en el sentido de que:
  - Nuestra vista del libro (WS/REST) puede ir por detrás del CLOB.
  - Entre “colocar UP” y “colocar DN” hay un retraso (delay + latencia de red).
- **No es un bug del bot** que se “arregle” con un parámetro: es la naturaleza de dos órdenes separadas y de la latencia. Sin matching atómico UP+DN en el CLOB, un cierto % de one-legs es inevitable.

---

## 5. Ajustes que puedes probar (sin promesa de eliminarlos)

- **`ORDER_SIDES_DELAY_SECONDS`**: ahora 2.  
  - **Bajar** (ej. 0.5–1): las dos órdenes están en el libro con menos diferencia de tiempo; puede ayudar a que ambas vean un libro más parecido. Riesgo: más llamadas seguidas, algo más de 429.  
  - **Subir**: menos 429, pero más tiempo para que el precio se mueva entre UP y DN.
- **`PLACE_45_5M_ENTRY_WINDOW_SECONDS`**: entrar cuando “Starts in” ≤ 300. Entrar **un poco antes** (ej. 360) puede ponerte en mercados más 50/50; entrar **más tarde** puede darte libro más movido.
- **`VOLATILITY_FILTER_PCT`**: subir un poco (ej. 0.7–1.0) para no entrar cuando BTC se mueve mucho y el libro es más inestable.
- **One-leg profit**: mantener activado (`ONE_LEG_PROFIT_MIN_BID=0.46`) para que cuando haya 1/2, al menos puedas cerrar en profit si el bid lo permite.

---

## 6. Conclusión

- **Problema real:** one-legs se forman porque (1) a veces solo una orden se coloca (fallo API) o (2) ambas se colocan pero solo una tiene contrapartida a 0.45 (liquidez asimétrica, movimiento de precio, latencia, no-atomicidad).
- **Desinc:** existe en el sentido de retraso entre nuestra vista del libro y el CLOB, y entre la primera y la segunda orden.
- **Control total no es posible** con el diseño actual del CLOB; el bot ya aplica varias mitigaciones (depth check, skip first market, retry/cancel, one-leg profit, no abrir siguiente en 1/2). Puedes afinar con los parámetros anteriores, pero un cierto % de one-legs seguirá siendo posible.
