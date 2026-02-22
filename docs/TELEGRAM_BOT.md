# Bot de Telegram — Configuración y uso

Bot de control y dashboard para poly-autobetting: resumen de wallet, posiciones, Redeem all, reinicio y pausa de place_45 y copy_trader.

---

## 1. Crear el bot con BotFather (Telegram)

1. Abre Telegram y busca **@BotFather**.
2. Envía `/newbot`.
3. Sigue las instrucciones: nombre del bot (ej. "Poly Autobetting") y nombre de usuario (debe terminar en `bot`, ej. `poly_autobetting_bot`).
4. BotFather te devuelve un **token** (ej. `123456789:ABCdefGHI...`). **Cópialo**.
5. En el proyecto, en el archivo **`.env`**, añade:
   ```env
   TELEGRAM_BOT_TOKEN=123456789:ABCdefGHI...
   ```
6. (Opcional) Para restringir quién puede usar el bot: `TELEGRAM_ALLOWED_CHAT_IDS=tu_chat_id` (varios separados por coma). Si está vacío, cualquiera puede usar el bot.

**Para recibir alertas push (ganancias y errores)** necesitas sí o sí:
- `TELEGRAM_ALLOWED_CHAT_IDS=tu_chat_id` en `.env` (uno o más IDs separados por coma).
- **Tener `telegram_bot.py` en ejecución** (o `run_all.py`). El bot lee `data/bot_alerts.jsonl` cada 15 s y envía los mensajes pendientes a esos chats.

**Cómo obtener tu `chat_id`:**
1. Envía `/start` a tu bot en Telegram.
2. Abre en el navegador: `https://api.telegram.org/bot<TU_TOKEN>/getUpdates`.
3. Busca `"chat":{"id": 123456789}` — ese número es tu chat_id. Ponlo en `.env`: `TELEGRAM_ALLOWED_CHAT_IDS=123456789`.

Si no configuras `TELEGRAM_ALLOWED_CHAT_IDS` o no tienes el bot Telegram corriendo, **no recibirás ninguna alerta** (ni redeems ni errores); el bot 5m/15m sigue escribiendo en el fichero pero nadie las reenvía.

---

## 2. Alertas push (ganancias, errores, bails)

| Tipo      | Cuándo se envía | Ejemplo |
|-----------|------------------|---------|
| **Ganancia** | Cada redeem exitoso (relayer u on-chain) | 💰 ✅ Redeem +$1.20 \| Sesión: +$5.00 (ROI +3.9%) |
| **Error** | Bail-out fallido, redeem on-chain fallido, errores graves | 🚨 ERROR [5m] … |
| **Crítico** | Stop-loss de sesión, etc. | 🚨🚨 CRÍTICO [5m] … |
| **Aviso** | Bail-out ejecutado, relayer → on-chain | ⚠️ [5m] BAIL-OUT UP 14sh … |

Requisitos: ver punto 1 (TELEGRAM_ALLOWED_CHAT_IDS + telegram_bot.py en ejecución).

---

## 3. Scripts relacionados

| Script | Descripción |
|--------|-------------|
| **`scripts/telegram_bot.py`** | Bot de Telegram (dashboard, botones). Requiere `TELEGRAM_BOT_TOKEN` en `.env`. |
| **`scripts/run_telegram_bot_loop.py`** | Lanza el bot con auto-reinicio si se cae (red/luz). |
| **`scripts/run_all.py`** | Lanza place_45 + copy_trader + telegram_bot en 3 ventanas; los botones Restart reinician los bots. |
| **`scripts/redeem_manual.py`** | Redeem manual (gasless). El botón "Redeem all" del Telegram ejecuta este script. |

**Comandos:**

```powershell
# Solo el bot Telegram
python scripts/telegram_bot.py

# Bot con auto-reinicio
python scripts/run_telegram_bot_loop.py

# Los 3 bots (place_45, copy_trader, telegram)
python scripts/run_all.py
```

---

## 4. Botones y comportamiento

Tras enviar **/start** aparecen cuatro botones:

| Botón | Acción |
|-------|--------|
| **Summary** | Actualiza y muestra el dashboard (wallet, USDC.e, POL, posiciones, ROI 24h). |
| **Pos** | Lista de posiciones (mercado, valor, ROI %). |
| **Bots** | Submenú: place_45 y copy_trader. |
| **Redeem all** | Ejecuta redeem manual (gasless). Ver lógica abajo. |

### Bots → place_45 / copy_trader

- **Restart** — Pide reinicio del bot. Tras ejecutarse, **vuelve a Summary** con mensaje "✅ place_45: restarted." o "❌ ..." si falla.
- **Pause** — Pausa el bot (crea archivo en `data/`). **Vuelve a Summary** con "✅ place_45 paused."
- **Resume** — Quita la pausa. **Vuelve a Summary** con "✅ place_45 resumed."
- **Restart Telegram bot** — Reinicia solo el proceso del bot Telegram (cooldown 45 s).
- **Parameters** — Muestra parámetros actuales (env) del bot.

---

## 5. Lógica de alertas (Redeem all y acciones)

- **Redeem all**
  1. Al pulsar: el mensaje pasa a "**Redeem all** — In progress… This may take up to 2 minutes."
  2. Se ejecuta `scripts/redeem_manual.py` (hasta 2 min).
  3. Al terminar: **siempre se vuelve a Summary** (dashboard actualizado) con una línea encima:
    - **✅ Redeem all finished successfully.** (y opcionalmente un resumen corto del script).
    - **❌ Redeem all failed** (código X) + mensaje corto de error.
    - **❌ Redeem all timeout** si tarda más de 2 minutos.

- **Restart place_45 / copy_trader**
  - Tras la petición de reinicio se **vuelve a Summary** con "✅ place_45: …" o "❌ place_45: …".

- **Pause / Resume**
  - Tras la acción se **vuelve a Summary** con "✅ place_45 paused." / "✅ place_45 resumed." (o copy_trader).

Así todas las acciones que cambian estado te devuelven al Summary con un mensaje claro de si ha ido bien o mal.

---

## 6. Leyenda de emojis en mensajes

| Emoji | Uso |
|-------|-----|
| ✅ | Acción correcta (redeem OK, restart/pause/resume OK). |
| ❌ / ⚠️ | Error o aviso (redeem fallido, timeout, error de reinicio). |
| 🔄 | En curso (Redeem all in progress). |
| 📊 | Dashboard / Summary. |
| 📋 | Posiciones. |
| 🤖 | Bots. |
| 💰 | Redeem / dinero. |

---

## 7. Telegram y bot 5m: ¿puede interferir con compras o APIs?

**No interrumpe compras.** El bot Telegram es otro proceso: no cancela órdenes ni modifica lo que hace el bot 5m. Las compras las hace solo el bot 5m.

**APIs compartidas.** Telegram y el bot 5m usan la misma wallet y las mismas APIs (Polymarket CLOB, relayer, etc.):
- **Dashboard (Summary):** Telegram hace lecturas (balance, posiciones). Son pocas llamadas al abrir el dashboard; no afectan a que una orden del 5m se ejecute.
- **Redeem desde Telegram:** Si pulsas "Redeem" (Relayer u Onchain) mientras el bot 5m está corriendo, **ambos pueden usar el relayer/API a la vez**. El relayer tiene límite (p. ej. 25/min, 100/día). Si los dos piden redeems en el mismo minuto, es posible recibir **429 (rate limit)** en uno de los dos.

**Recomendación:** Evitar usar "Redeem all" en Telegram justo cuando el bot 5m está en una pasada de redeems. Si quieres hacer redeem manual, pausa antes el bot 5m (Bots → Pause 5m) o espera a que no esté en plena pasada. El bot Telegram registra en log cuando detecta que el 5m está activo y el usuario lanza Redeem, para poder revisar si hubo 429.

**Resumen:** Telegram no anula ni bloquea compras del 5m. El único riesgo es compartir límite de tasa (429) si Redeem en Telegram y redeems automáticos del 5m coinciden; se mitiga espaciando o pausando el 5m al hacer redeem manual.

---

## 8. Requisitos y fallos frecuentes

- **`.env`**: `TELEGRAM_BOT_TOKEN` obligatorio. Opcional: `TELEGRAM_ALLOWED_CHAT_IDS`, `POLYMARKET_PRIVATE_KEY` (y Builder si usas Redeem) para que el dashboard y el redeem funcionen.
- **Reinicio desde Telegram**: Para que "Restart" reinicie place_45 o copy_trader, hay que arrancar con **`run_all.py`** (o que los bots estén gestionados por los launchers con PID; ver README).
- **Logs**: `logs/telegram_bot.log`.

Más checklist rápido: [TELEGRAM_CHECKLIST.md](TELEGRAM_CHECKLIST.md).
