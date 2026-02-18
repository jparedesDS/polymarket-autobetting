# Cómo obtener las credenciales

## 1. Builder API Key + Secret + Passphrase (auto-redeem gasless)

**Para qué sirve:** Redimir posiciones ganadoras sin pagar gas (el bot cobra automáticamente cuando resuelve el mercado).

**Dónde se obtiene:**

1. Entra en Polymarket con tu wallet (la misma que usas en el bot).
2. Abre: **https://polymarket.com/settings?tab=builder**
   - O: clic en tu avatar → **Builders** → pestaña de ajustes.
3. En la sección **"Builder API Keys"** (o "Builder Keys"):
   - Clic en **"+ Create New"** (Crear nueva).
4. Polymarket te mostrará **una sola vez** tres valores:
   - **API Key** (ej: `019c52f1-ef01-79af-873d-55d85d86a66d`)
   - **Secret**
   - **Passphrase**
5. **Cópialos y guárdalos en ese momento.** Si cierras la ventana sin guardarlos, no podrás ver el Secret ni el Passphrase otra vez y tendrás que crear una **nueva** clave.

**En tu .env:**

```env
POLYMARKET_BUILDER_API_KEY=019c52f1-ef01-79af-873d-55d85d86a66d
POLYMARKET_BUILDER_SECRET=el_secret_que_te_muestren
POLYMARKET_BUILDER_PASSPHRASE=el_passphrase_que_te_muestren
```

**Sobre el valor que ya tienes (`019c52f1-ef01-79af-873d-55d85d86a66d`):**  
Sí, tiene pinta de ser una **Builder API Key** (formato UUID). Pero el bot necesita **los tres**: Key + Secret + Passphrase. Si cuando la creaste no guardaste el **Secret** y el **Passphrase**, no hay forma de recuperarlos. En ese caso crea una **nueva** clave en Builder Keys, copia los tres valores y ponlos en el `.env`. La clave antigua puedes dejarla (o revocarla si Polymarket lo permite).

---

## 2. API Secret y Passphrase de Polymarket (CLOB) — opcional

**Para qué sirve:** Son las credenciales de la API del order book (CLOB). El bot puede **derivarlas automáticamente** desde tu clave privada; por eso son opcionales.

**¿Hace falta conseguirlas a mano?** **No.** Si no pones `POLYMARKET_API_KEY`, `POLYMARKET_API_SECRET` ni `POLYMARKET_PASSPHRASE` en el `.env`, el bot usa `derive_api_key()` con tu clave privada y ya puede operar (colocar órdenes, etc.).

Solo tendrías que rellenarlas si quisieras usar unas credenciales de API que tú mismo generaste antes (por ejemplo con `createOrDeriveApiKey()` en código). Para uso normal del bot, **déjalas vacías** y que las derive él.

---

## Resumen

| Credencial | Dónde | ¿Obligatorio? |
|------------|--------|----------------|
| **Builder API Key + Secret + Passphrase** | polymarket.com/settings?tab=builder → Builder Keys → Create New. Copiar los 3 al crearla. | No. Sin ellos el bot funciona pero tendrás que reclamar/cobrar posiciones a mano en Polymarket. |
| **POLYMARKET_API_KEY / SECRET / PASSPHRASE** (CLOB) | No hace falta obtenerlas; el bot las deriva de tu clave privada. | No. Déjalas vacías. |
