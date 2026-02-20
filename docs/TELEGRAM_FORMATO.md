# Formato de mensajes del bot Telegram

## Limitaciones de la API

- **Tamaño de fuente:** Telegram no permite cambiar el tamaño de fuente. Solo hay un tipo de letra normal y el bloque de código (monospace).
- **Centrado:** No existe centrado nativo. Se simula con espacios dentro de un bloque de código (```), donde el ancho de cada carácter es fijo en monospace.
- **Formato:** Se usa `parse_mode="Markdown"`: `**negrita**`, `_cursiva_`, `` `código` ``, ``` bloque de código ```.

## Cómo lo hace este bot

1. **Título** en negrita con emoji (ej. `📊 **DASHBOARD**`) para que destaque.
2. **Bloque de código** (```) con el contenido importante: en monospace las líneas se centran añadiendo espacios a la izquierda hasta un ancho fijo (30 caracteres). Así el texto se ve más ordenado y “profesional”.
3. **Más líneas en blanco** dentro del bloque para dar aire y que el mensaje no quede apretado.
4. **Posiciones:** mismo esquema: título **POSICIONES** y bloque centrado con cada mercado y debajo su precio y PnL.

Si en algún cliente los emojis ocupan más de un carácter, el centrado puede desviarse un poco; en la mayoría se ve correcto.
