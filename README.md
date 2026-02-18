# poly-autobetting

Copia del proyecto [0xalexkxk/poly-autobetting](https://github.com/0xalexkxk/poly-autobetting).

Bot de trading automático para mercados de predicción BTC 15 minutos en Polymarket. Coloca órdenes límite a 45c en UP y DOWN, monitorea posiciones con precios en tiempo real por WebSocket y redime posiciones resueltas vía relayer gasless.

## Requisitos

- Python 3.10+
- Cuenta en Polymarket con credenciales API

## Instalación

```powershell
cd poly-autobetting
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Configuración

1. Copia el archivo de ejemplo:
   ```powershell
   copy .env.example .env
   ```

2. Edita `.env` con tus datos (ver abajo qué necesitas para tu wallet).

## Ejecución

```powershell
.\venv\Scripts\Activate.ps1
python scripts/place_45.py
```

## Aviso

Este software es con fines educativos. Operar en mercados de predicción implica riesgo. Úsalo bajo tu responsabilidad.
