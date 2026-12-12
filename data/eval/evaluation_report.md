# Reporte de Evaluación — TrackFlow Sales Forecast

## Diagnóstico

**Clasificación:** Overfitting

### Evidencia

La brecha entre error de entrenamiento (10,723 EUR) y validación (38,304 EUR) es de 27,581 EUR (ratio 2.57x), y se mantiene amplia incluso al 100% de los datos. Esto indica que el modelo memoriza ruido de entrenamiento y no generaliza bien.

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
| 1 | 4 | 4 | 25,512 | 37,359 | 4.5% |
| 2 | 20 | 4 | 213,030 | 253,749 | 24.5% |
| 3 | 36 | 4 | 25,166 | 28,460 | 2.9% |
| 4 | 52 | 4 | 57,579 | 65,072 | 6.3% |
| 5 | 68 | 4 | 187,000 | 193,012 | 14.5% |


### Métricas agregadas (media ± std)

| Métrica | Media (EUR) | Desviación estándar (EUR) |
|---------|------------|--------------------------|
| MAE train | 13,205 | 17,992 |
| MAE val | 101,657 | 91,213 |
| RMSE train | 16,849 | 19,168 |
| RMSE val | 115,531 | 101,668 |
| RMSE val (% avg) | 10.5% | — |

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
| 20% | 7 | 30,272 | 507,859 |
| 40% | 26 | 5,844 | 346,488 |
| 60% | 45 | 6,275 | 257,132 |
| 80% | 64 | 8,034 | 159,523 |
| 100% | 84 | 10,723 | 38,304 |

---

## Métricas y Justificación

**Métrica principal: MAE (Mean Absolute Error)**

Para TrackFlow, **sobreestimar las ventas es más costoso que subestimarlas**: una predicción demasiado alta lleva a sobredimensionar capacidad de almacén y contratar capacidad de transporte que queda ociosa. El MAE es la métrica más interpretable para este caso porque expresa el error promedio en las mismas unidades (EUR) y permite a Thomas y Ana entender directamente cuánto se desvía la predicción del ingreso real cada mes. RMSE se reporta como complemento porque penaliza más los errores grandes, útiles para detectar meses atípicos.

### Resultados consolidados

- **MAE val:** 101,657 ± 91,213 EUR
- **RMSE val:** 115,531 ± 101,668 EUR (10.5% del ingreso promedio)
- **Revenue promedio mensual (referencia):** ~770,000 EUR

Con un MAE de 101,657 ± 91,213 EUR (13.2% del ingreso mensual promedio), el error del modelo está dentro de un rango manejable para la operación. Un error de esta magnitud permite a TrackFlow planificar capacidad con un colchón razonable sin incurrir en sobrecostos excesivos.

---

## Acción Correctiva Detallada

1. Aumentar la regularización de XGBoost (gamma, lambda, alpha).
2. Reducir max_depth de 5 a 3 para limitar la complejidad.
3. Incrementar min_child_weight para evitar splits en hojas pequeñas.
4. Si persiste, evaluar si agregar más datos históricos (cuando estén disponibles) reduce la brecha.

---

*Reporte generado automáticamente por `scripts/evaluate_sales_forecast.py` (HITO 25).*
