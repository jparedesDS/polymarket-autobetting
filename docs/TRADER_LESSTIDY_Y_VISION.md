# Trader @lesstidy (Twitter) y cómo encaja con nuestra visión

Referencia: hilo de Twitter sobre un trader en Polymarket con 0 pérdidas en 414 apuestas, ~15k$ en pocos meses, “entrando tarde” y buscando ganancias pequeñas (1–20%). Perfil: [polymarket.com/@lesstidy](https://polymarket.com/@lesstidy).

---

## 1. Qué dice el tweet vs qué hacemos nosotros

| Aspecto | Trader del tweet (@lesstidy) | Nuestro bot (place_45_5m) |
|--------|------------------------------|----------------------------|
| **Cuándo entra** | **Tarde** (no al abrir) | **Al abrir** la ventana 5m (primeros 180s) |
| **Objetivo** | Ganancias pequeñas 1–20%, muy selectivo | Par completo UP+DN @ 0.45 → edge ~11% por par; si solo llena una rama → bail o single leg |
| **Riesgo** | 0 pérdidas en 414 → muy poca exposición por trade, mucha selección | Riesgo controlado con Kelly, bail-out y límite de mercados; asumimos single leg cuando no llenan las dos |
| **Estilo** | “No trata Polymarket como gambling”, disciplina | Sistemático: mismo precio, mismo tamaño, entrada secuencial UP→DN, redeems automáticos |

Conclusión rápida: **no es la misma estrategia**. Nosotros buscamos **par completo al abrir** (comprar barato las dos ramas); él parece buscar **entradas tardías y muy selectivas** con ganancias modestas por operación.

---

## 2. “Primera ventana” y “comprar más bajo”: dos ideas distintas

Tu duda: *“encontrar la primera ventana en la que abre el mercado para comprar las acciones más bajas”*.

Hay que separar dos cosas:

- **“Primera ventana” = cuando abre el mercado 5m**  
  - Es **nuestro** enfoque: entrar en los primeros minutos de la ventana para colocar UP y DN @ 0.45 y que nos llenen (liquidez, menos movimiento del precio).  
  - No es lo que describe el tweet para @lesstidy: él entra **tarde**.

- **“Comprar las acciones más bajas”** puede ser:
  - **A)** Precio bajo al abrir (ej. 0.45) → lo que ya hacemos.  
  - **B)** Comprar cuando el mercado **dip**ea (ej. UP a 0.38 porque BTC cae y la gente vende UP) → eso es **entrar en un dip**, no “primera ventana”.  
  - **C)** Entrar **cerca del cierre** cuando ya casi se sabe el resultado y el mercado está “mal de precio” → más parecido a lo que suena “entrar tarde”.

El tweet encaja más con **entrar tarde y con mucho filtro** (B o C), no con “correr a la primera ventana”. Por tanto:

- **Nuestra visión actual** = primera ventana, par completo @ 0.45, disciplina de tamaño y redeems.  
- **Su estilo** = otra filosofía (tarde, pocas operaciones, ganancias pequeñas por trade).  
- **Encaje**: podemos **aprender** de él (timing, tamaño, tipos de mercados), pero **no** es “implementar la primera ventana mejor”; es más bien “¿queremos en el futuro un modo más selectivo / tardío?”.

---

## 3. ¿Encaja en nuestra visión?

- **Sí encaja como referencia y estudio:**  
  - Ver en qué mercados opera (crypto 5m/15m, etc.).  
  - Ver si compra más UP o más DN, si vende antes de resolución o hold to resolution.  
  - Ver tamaño por trade y horarios → nos da ideas para **afinar** (por ejemplo ventana de entrada o filtros), no para sustituir la lógica actual.

- **No encaja como “copiar tal cual” sin cambiar visión:**  
  - Nuestro núcleo es **par completo al abrir**, no “entrar tarde buscando 1–20%”.  
  - Implementar un “modo lesstidy” sería **otra estrategia** (entrada tardía, más selectiva, posiblemente solo una rama), no un ajuste menor.

Recomendación: **dejar el run actual estable** con lo que acabamos de tocar (logs, cache, debug, etc.). Cuando todo vaya bien, **investigar** a @lesstidy por API y, si quieres, en el futuro valorar **opciones** (por ejemplo filtros de horario, o “solo entrar si el libro está muy equilibrado”, o un modo copy/selectivo distinto).

---

## 4. Cómo investigar al trader por API

Necesitamos la **wallet (address)** del perfil. El perfil es `@lesstidy`; la API de Data suele usar `user=0x...`.

### Opción A: Obtener la address desde la web/API

- En el perfil de Polymarket a veces se ve la address en la URL o en “Activity” (transacciones).  
- O usar la **Gamma API** de búsqueda (si está disponible):
  - `GET https://gamma-api.polymarket.com/public-search?q=lesstidy&search_profiles=true`
  - En la respuesta puede venir el perfil con wallet asociado.

### Opción B: Usar nuestro script con la address

Cuando tengas la address (`0x...`):

```bash
python scripts/tools/study_trader.py 0x...
```

Eso usa la Data API (`/activity` con `type=TRADE`, `/positions`) y muestra:

- Número de BUY vs SELL, volumen, mercados distintos.  
- Si suele hacer hold to resolution o vender antes.  
- Precio medio de venta (cerca de 1.0 = cierra ganador; más bajo = take-profit intermedio).  
- Lado Yes/Up vs No/Down.

Para ir más allá (ej. “¿entra más al inicio o al final de la ventana 5m?”), habría que:

- Tomar cada trade y su `timestamp`.  
- Obtener el `condition_id` / slug del mercado y la ventana (inicio/fin del 5m).  
- Calcular “segundos desde apertura del mercado” o “segundos hasta cierre” y hacer histogramas.

Eso sería una **extensión** de `study_trader.py` (por ejemplo un script que, dado `user=0x...`, descargue actividad y añada “minutos desde apertura” por mercado 5m).

---

## 5. Resumen

- **Tweet:** trader 0 pérdidas, entra **tarde**, ganancias 1–20%, mucha disciplina.  
- **Nosotros:** entrada al **abrir** la ventana 5m, par UP+DN @ 0.45, redeems y bails automáticos.  
- **“Primera ventana”** en nuestro contexto = abrir del mercado para colocar el par barato; **no** es lo mismo que “entrar tarde” como @lesstidy.  
- **Encaja** como **estudio e inspiración** (timing, tamaño, selección), **no** como reemplazo de la visión actual.  
- **Siguiente paso práctico:** cuando el run vaya bien, obtener la wallet de @lesstidy (web o Gamma search) y ejecutar `study_trader.py`; si quieres, luego podemos añadir análisis de “minutos desde apertura” para ver si realmente entra tarde en ventanas 5m.
