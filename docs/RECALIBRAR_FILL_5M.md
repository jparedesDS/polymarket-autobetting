# Recalibrar fill 5m con tu dataset (14 dias CSV)

Si el **fill real** del bot 5m se queda en 40–50% y el modelo está en 78%, el E[ROI] y el summary engañan. Usa tu CSV de 14 días para sacar un fill de referencia y alinear el bot y el backtest.

---

## 1. Tener el CSV 5m (14+ días)

Si ya lo tienes (ej. `data/dataset_5m_14d.csv`), úsalo. Si no:

```bash
python scripts/tools/download_dataset.py --days 14 --interval 5m --out data/dataset_5m_14d.csv
```

(Sin `--skip-clob` para que salga el fill proxy desde CLOB.)

---

## 2. Analizar y obtener fill proxy

```bash
python scripts/tools/analyse_dataset.py data/dataset_5m_14d.csv --interval 5m
```

Al final verás algo como:

- **Fill rate (proxy desde CLOB):** X% (ambos ask>=0.45).
- **Valores sugeridos:**  
  `PLACE_45_5M_P_BOTH_FILL_MODEL=0.XX`  
  y opción conservadora si el fill real del bot sigue bajo.

---

## 3. Poner el valor en .env

Copia el valor sugerido (o el conservador) a tu `.env`:

```env
PLACE_45_5M_P_BOTH_FILL_MODEL=0.50
```

(Usa el número que te haya dado el análisis; 0.50 es solo ejemplo.)

---

## 4. Backtest con el mismo dataset

Para que el backtest use **tu** CSV y la **curva fill 5m** (más baja que 15m):

```bash
python scripts/tools/backtest_kelly.py --csv data/dataset_5m_14d.csv --fill-both 0.50 --bail-price 0.68 --sims 10000
```

O sin `--fill-both` para usar la curva 5m por volumen (ya más conservadora que 15m).

---

## Resumen

| Paso | Comando / acción |
|------|-------------------|
| 1 | Tener CSV 5m 14d (download_dataset si hace falta). |
| 2 | `analyse_dataset.py <csv> --interval 5m` → ver fill proxy y sugerencia. |
| 3 | Poner `PLACE_45_5M_P_BOTH_FILL_MODEL=<valor>` en `.env`. |
| 4 | Backtest con `--csv <tu_csv>` y opcionalmente `--fill-both <valor>`. |

Así el **modelo** de fill y el **backtest** quedan alineados con tu dataset y el fill real del bot deja de “verse mal” en el summary.
