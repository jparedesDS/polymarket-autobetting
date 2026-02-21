# Instalar Python en Windows (para poder usar el bot)

## Paso 1: Descargar Python

1. Abre el navegador y ve a: **https://www.python.org/downloads/**
2. Pulsa el botón amarillo **"Download Python 3.x.x"** (la versión más reciente).
3. Se descargará un archivo como `python-3.12.x-amd64.exe`.

## Paso 2: Instalar (MUY IMPORTANTE: marcar "Add to PATH")

1. Abre el archivo que descargaste (doble clic).
2. **En la primera pantalla**, abajo del todo, **marca la casilla**:
   - **"Add python.exe to PATH"** (o "Añadir Python al PATH").
3. Luego pulsa **"Install Now"**.
4. Cuando termine, pulsa **"Close"**.

Si no marcas "Add to PATH", Windows no encontrará el comando `python` en PowerShell.

## Paso 3: Cerrar y abrir de nuevo PowerShell

- Cierra **completamente** la ventana de PowerShell (o Cursor).
- Vuelve a abrir PowerShell o Cursor.
- Sin esto, el sistema no verá el nuevo `python`.

## Paso 4: Comprobar que Python está instalado

En PowerShell escribe:

```powershell
python --version
```

Deberías ver algo como: `Python 3.12.x`

Si sigue saliendo "Python was not found":
- Ve a **Configuración de Windows** → **Aplicaciones** → **Configuración avanzada** → **Alias de ejecución de aplicaciones**.
- **Desactiva** las dos opciones que digan "Instalador de Python" / "Python 3".
- Cierra y abre de nuevo PowerShell y prueba otra vez `python --version`.

## Paso 5: Crear el entorno e instalar dependencias

Solo cuando `python --version` funcione, ejecuta:

```powershell
cd "C:\Users\Jose Paredes\poly-autobetting"
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Verás `(venv)` al inicio de la línea cuando el entorno esté activado.

## Paso 6: Ejecutar el bot

```powershell
python scripts/place_45.py
```

---

**Resumen:** Primero instala Python desde python.org **marcando "Add python.exe to PATH"**, cierra y abre de nuevo la terminal, y luego sí podrás crear el venv e instalar dependencias.
