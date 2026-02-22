# Lógica de las dos ramas (UP/DN), precio y por qué entrar rápido

Respuestas directas a: beneficio de entrar rápido, lógica de las dos ramas, y si usamos el mismo precio o no.

---

## 1. ¿Qué es el mercado? (binario)

Cada mercado 5m es del tipo **“¿BTC sube o baja en los próximos 5 minutos?”**:

- **UP** = “BTC sube”. 1 share paga **$1** si gana, **$0** si pierde.
- **DN** = “BTC baja”. 1 share paga **$1** si gana, **$0** si pierde.

Solo uno puede ganar. Entre los dos, **siempre** reparten exactamente **$1 por par**:  
si UP gana, UP paga $1 y DN paga $0; si DN gana, al revés.

---

## 2. Lógica de las dos ramas: **mismo precio y mismo tamaño**

El bot pone **las dos** a la vez (o casi):

- **UP**: compra X shares al precio **0.45** (limit).
- **DN**: compra X shares al precio **0.45** (limit).

Es decir:

- **Mismo precio en las dos ramas:** 0.45 (o `ORDER_PRICE` si usas ajuste por fee). No usa precios distintos para UP y DN.
- **Mismo número de shares** en cada rama (X UP y X DN), repartiendo el presupuesto 50% UP / 50% DN.

Objetivo: quedar **hedgeado** (cubierto): tengas quien gane, recibes lo mismo por el par.

---

## 3. ¿Por qué interesa “igualar shares” y entrar rápido?

### Si **ambas** llenan (par completo)

- Pagas: **2 × 0.45 × X** = 0.90 × X (por X shares en cada lado).
- Al resolver: el lado ganador paga **$1 × X**, el perdedor $0.  
  Total que recibes = **$1 × X**.
- Beneficio por par: **1.00 − 0.90 = 0.10** por share de cada lado → **~+11%** de ganancia (edge) una vez descontados fees.

Ahí no apuestas dirección: da igual si gana UP o DN; tu resultado es el mismo (el spread 0.10 por par).

### Si **solo una** rama llena (single leg)

- Tienes, por ejemplo, 10 UP y 0 DN.  
  Si BTC **sube** → ganas $10 (menos lo pagado).  
  Si BTC **baja** → esas 10 UP valen $0 y pierdes lo que pagaste (más fees, posible bail-out).  
  Es decir: **estás apostando dirección** y el riesgo es alto.

Por eso interesa **“igualar shares”**: tener **las dos ramas llenas con el mismo tamaño** para no tener exposición direccional y quedarte solo con el edge del par completo.

**Entrar rápido** ayuda a eso:

- Pones **UP y DN en el libro** lo antes posible al **mismo precio (0.45)**.
- Así es más probable que **las dos** órdenes se crucen con el mercado (que alguien te venda UP y alguien te venda DN a 0.45) **antes** de que el precio se mueva.
- Si entras lento, puede llenar solo una rama (por ejemplo solo UP) y la otra ya no está a 0.45 → te quedas en single leg y pierdes la “igualdad” de shares.

Resumen: el beneficio de entrar rápido es **maximizar la probabilidad de que llenen las dos ramas** y tengas el mismo número de shares en cada una (par completo), en lugar de quedarte con una sola rama (single leg) y apostar dirección.

---

## 4. ¿Mismo precio o precios distintos?

En este bot:

- **Siempre el mismo precio** para UP y para DN: **0.45** (salvo el pequeño ajuste opcional por fee, que se aplica igual a ambos).
- No usa precios distintos por rama. Si usaras, por ejemplo, UP a 0.44 y DN a 0.46, estarías inclinando la posición (más caro un lado que el otro) y la lógica dejaría de ser “par neutral a 0.45”.

La fórmula del edge cuando **ambas** llenan es:

`edge ≈ (1.00 − 2×0.45) / (2×0.45) ≈ +11.1%`

y eso exige **mismo precio** en las dos ramas (0.45 cada una).

---

## 5. Resumen en tres líneas

| Pregunta | Respuesta |
|----------|-----------|
| **Beneficio de entrar rápido** | Poner UP y DN en libro pronto al mismo precio para que **las dos** llenen y quedes con **shares igualados** (par completo), no solo una rama (single leg). |
| **Lógica de las dos ramas** | Comprar **UP y DN** al **mismo precio** y **mismo tamaño** para quedar cubierto: quien gane, recibes $1 por par y pagas 0.90 → ganancia fija por par. |
| **¿Mismo precio o distinto?** | **Mismo precio** (0.45) en las dos ramas. Precios distintos romperían el par neutral y te harían apostar dirección. |

En resumen: **mismo precio en ambas ramas, mismo tamaño, y entrar rápido para igualar shares y capturar el edge del par completo, no el riesgo del single leg.**
