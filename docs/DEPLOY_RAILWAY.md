# Despliegue en Railway (arb_bot o place_45_5m)

Pasos para correr **arb_bot** o **place_45_5m** 24/7 en [Railway](https://railway.com/) sin usar OpenClaw/Clawdbot. El bot se ejecuta en un contenedor conectado a tu repo de GitHub.

---

## 1. Cuenta y proyecto

1. Entra en **https://railway.com/** y crea cuenta (o inicia sesión).
2. Pulsa **"+ New"** (o "New Project").
3. Elige **"Deploy from GitHub repo"** y autoriza a Railway para acceder a tu GitHub.
4. Selecciona el repositorio **poly-autobetting** (o el nombre que tenga tu repo).
5. Railway creará un proyecto y desplegará. Por defecto puede intentar auto-detectar el tipo de proyecto; nosotros usamos **Python**.

---

## 2. Configurar el comando de inicio

Para que Railway ejecute el bot (y no un servidor web):

- En el proyecto, abre el **servicio** que se ha creado.
- Ve a **Settings** (o "Variables" / configuración).
- Busca **Start Command** (o "Build Command" / "Run Command") y configura por ejemplo:
  - **arb_bot:**  
    `python scripts/bots/arb_bot.py`
  - **place_45_5m:**  
    `python scripts/bots/place_45_5m.py`

Si Railway usa un archivo de configuración (p. ej. `railway.toml` o `Procfile`), puedes añadir en la raíz del repo:

**Procfile** (si Railway lo usa):
```
worker: python scripts/bots/arb_bot.py
```

O para 5m:
```
worker: python scripts/bots/place_45_5m.py
```

Así el proceso no termina y el bot corre en bucle (arb_bot cada ARB_SCAN_INTERVAL_SECONDS, place_45_5m según su loop).

---

## 3. Variables de entorno

En Railway: **Variables** (o "Environment" / "Env Vars") del servicio.

Añade las mismas que en tu `.env` local (nunca subas el `.env` al repo). Mínimo para **arb_bot**:

| Variable | Descripción |
|----------|-------------|
| `POLYMARKET_PRIVATE_KEY` | Clave privada de la wallet (sin 0x o con 0x). |
| `POLYMARKET_API_KEY` | (Opcional) Si usas API CLOB pregenerada. |
| `POLYMARKET_API_SECRET` | (Opcional) |
| `POLYMARKET_PASSPHRASE` | (Opcional) |

Opcionales para arb_bot (tienen valor por defecto en `src.config`):

- `ARB_THRESHOLD`, `ARB_FEE_ESTIMATE`, `ARB_SCAN_INTERVAL_SECONDS`, `ARB_MAX_MARKETS_PER_SCAN`, `ARB_EXCLUDE_BITCOIN`, `ARB_ONLY_BUY_BOTH`, etc.

Para **place_45_5m** necesitas además las variables `PLACE_45_5M_*` y las de Telegram si usas notificaciones.

Pulsa **"+ New Variable"** y añade cada clave/valor. Marca como secreta las que sean sensibles (private key, API secret).

---

## 4. Build y dependencias

Railway suele detectar Python y ejecutar `pip install -r requirements.txt` si existe. Asegúrate de tener en la raíz:

- **requirements.txt** con todas las dependencias (httpx, web3, py_clob_client, python-dotenv, etc.).

Si el proyecto no tiene `requirements.txt` en la raíz, créalo o indica en la configuración de Railway el comando de instalación correcto.

---

## 5. Comprobar el despliegue

- En el panel del servicio verás **Deploy Logs** (registros de despliegue y de la aplicación).
- Deberías ver líneas como:
  - arb_bot: `ARB bot started (threshold=..., execution=False)` y luego ciclos de escaneo.
  - place_45_5m: los logs habituales del bot 5m.
- Si el proceso termina con código 0, Railway puede marcar el deploy como "exited". Para un bot en bucle infinito, el servicio debe quedar "running"; si usas "worker" en Procfile, asegúrate de que Railway ejecute ese proceso como worker y no como web.

---

## 6. Resumen rápido

1. **Railway** → New Project → Deploy from GitHub → elegir repo.
2. **Start/run command:** `python scripts/bots/arb_bot.py` (o `place_45_5m.py`).
3. **Variables:** Añadir `POLYMARKET_PRIVATE_KEY` y el resto de env necesarias.
4. **requirements.txt** en la raíz para que instale dependencias.
5. Revisar **Deploy Logs** para confirmar que el bot arranca y sigue corriendo.

Con esto tienes el bot corriendo 24/7 sin Clawdbot ni OpenClaw; solo tu código y las APIs de Polymarket.
