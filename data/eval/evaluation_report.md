# Reporte de Evaluación — TrackFlow Sales Forecast

## Diagnóstico

**Clasificación:** Overfitting

### Evidencia

La brecha entre error de entrenamiento (2,329 EUR) y validación (5,044 EUR) es de 2,715 EUR (ratio 1.17x), y se mantiene amplia incluso al 100% de los datos. Esto indica que el modelo memoriza ruido de entrenamiento y no generaliza bien.

### Acción correctiva recomendada

1. Aumentar la regularización de XGBoost (gamma, lambda, alpha).
2. Reducir max_depth de 5 a 3 para limitar la complejidad.
3. Incrementar min_child_weight para evitar splits en hojas pequeñas.
4. Si persiste, evaluar si agregar más datos históricos (cuando estén disponibles) reduce la brecha.

---

## Validación Cruzada Temporal

**Estrategia:** `TimeSeriesSplit` con 5 folds sobre 96 meses de entrenamiento.

**Verificación de orden cronológico:** Cada fold preserva estrictamente el orden temporal. 
Ningún índice de validación aparece antes que uno de entrenamiento.

**Verificación de leakage en lags:** Las features de lag y rolling stats se calcularon 
**dentro de cada fold por separado** (usando `build_features_for_series()`), lo que garantiza 
que ningún lag mira hacia adelante en el tiempo.

### Resultados por fold

| Fold | Train size | Val size | MAE val (EUR) | RMSE val (EUR) | RMSE (% avg) |
|------|-----------|---------|--------------|---------------|-------------|
| 1 | 4 | 4 | 24,676 | 28,606 | 3.4% |
| 2 | 20 | 4 | 115,250 | 131,512 | 12.7% |
| 3 | 36 | 4 | 44,431 | 49,601 | 5.1% |
| 4 | 52 | 4 | 34,812 | 42,039 | 4.0% |
| 5 | 68 | 4 | 165,242 | 167,527 | 12.6% |


### Métricas agregadas (media ± std)

| Métrica | Media (EUR) | Desviación estándar (EUR) |
|---------|------------|--------------------------|
| MAE train | 74 | 27 |
| MAE val | 76,882 | 60,885 |
| RMSE train | 116 | 44 |
| RMSE val | 83,857 | 61,739 |
| RMSE val (% avg) | 7.6% | — |

> **Nota:** La desviación estándar refleja la estabilidad del modelo ante cambios en 
> la ventana de entrenamiento. Valores altos de std indican sensibilidad a qué porción 
> de datos se usa para entrenar.

---

## Curva de Aprendizaje

![Curva de aprendizaje](learning_curve.png)

**Interpretación:** ⚠️  Posible overfitting (brecha amplia train-val)

### Datos de la curva

| Fracción | Tamaño train | Error train (EUR) | Error val (EUR) |
|---------|-------------|------------------|----------------|
| 20% | 7 | 289 | 522,643 |
| 40% | 26 | 351 | 277,355 |
| 60% | 45 | 756 | 219,711 |
| 80% | 64 | 1,076 | 140,512 |
| 100% | 84 | 2,329 | 5,044 |

---

## Métricas y Justificación

**Métrica principal: MAE (Mean Absolute Error)**

Para TrackFlow, **sobreestimar las ventas es más costoso que subestimarlas**: una predicción demasiado alta lleva a sobredimensionar capacidad de almacén y contratar capacidad de transporte que queda ociosa. El MAE es la métrica más interpretable para este caso porque expresa el error promedio en las mismas unidades (EUR) y permite a Thomas y Ana entender directamente cuánto se desvía la predicción del ingreso real cada mes. RMSE se reporta como complemento porque penaliza más los errores grandes, útiles para detectar meses atípicos.

### Resultados consolidados

- **MAE val:** 76,882 ± 60,885 EUR
- **RMSE val:** 83,857 ± 61,739 EUR (7.6% del ingreso promedio)
- **Revenue promedio mensual (referencia):** ~770,000 EUR

Con un MAE de 76,882 ± 60,885 EUR (10.0% del ingreso mensual promedio), el error del modelo está dentro de un rango manejable para la operación. Un error de esta magnitud permite a TrackFlow planificar capacidad con un colchón razonable sin incurrir en sobrecostos excesivos.

---

## Acción Correctiva Detallada

1. Aumentar la regularización de XGBoost (gamma, lambda, alpha).
2. Reducir max_depth de 5 a 3 para limitar la complejidad.
3. Incrementar min_child_weight para evitar splits en hojas pequeñas.
4. Si persiste, evaluar si agregar más datos históricos (cuando estén disponibles) reduce la brecha.

---

*Reporte generado automáticamente por `scripts/evaluate_sales_forecast.py` (HITO 25).*
