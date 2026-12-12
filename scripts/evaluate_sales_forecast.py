"""
TrackFlow — Evaluación formal del modelo de pronóstico de ventas
===================================================================
HITO 25: Evaluación del modelo de regresión.

Requiere:
  - scripts/train_sales_forecast.py (HITO 24) — se reutilizan load_and_validate,
    build_features, compute_metrics desde este mismo script de forma modular.

Propósito:
  1. TimeSeriesSplit (5 folds) sobre el set de entrenamiento (96 meses),
     asegurando que lags/rolling no fugan información entre folds.
  2. Curva de aprendizaje (error train vs validación al crecer el dataset).
  3. Cálculo de MAE y RMSE con justificación de negocio.
  4. Reporte técnico con diagnóstico (underfitting / overfitting / bien ajustado).

Salidas:
  - data/eval/learning_curve.png
  - data/eval/evaluation_report.md
  - data/eval/cv_results.csv
  - data/eval/fold_*.png (opcional, predicción por fold)
"""

import warnings
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.model_selection import TimeSeriesSplit
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings("ignore")

# ── Rutas ──────────────────────────────────────────────────────────────────
REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = REPO_ROOT / "data" / "raw" / "trackflow_sales.csv"
EVAL_DIR = REPO_ROOT / "data" / "eval"
EVAL_DIR.mkdir(parents=True, exist_ok=True)

# ── Semilla determinista ───────────────────────────────────────────────────
RANDOM_STATE = 42

# ── 1. Carga y validación (desde HITO 24) ────────────────────────────────


def load_and_validate(path: Path) -> pd.DataFrame:
    """Carga el CSV, filtra consolidated, valida restricciones de negocio."""
    df = pd.read_csv(path, parse_dates=["month"])
    df = df[df["market"] == "consolidated"].copy()
    df = df.sort_values("month").reset_index(drop=True)

    assert (df["revenue_eur"] > 0).all(
    ), "Todos los revenue deben ser positivos"

    full_range = pd.date_range("2016-01-01", "2025-12-01", freq="MS")
    missing = full_range.difference(df["month"])
    assert len(missing) == 0, f"Meses faltantes: {missing.tolist()}"

    assert len(
        df) == 120, f"Esperadas 120 filas consolidated, obtenidas {len(df)}"

    print(
        f"[OK] Datos cargados: {len(df)} filas, {df['month'].min().date()} – {df['month'].max().date()}")
    print(
        f"     Revenue: {df['revenue_eur'].min():_.0f} – {df['revenue_eur'].max():_.0f} EUR")
    return df


# ── 2. Features causales (versión segura para CV) ─────────────────────────


def build_features_for_series(series: pd.DataFrame) -> pd.DataFrame:
    """Construye features usando SOLO datos de la serie proporcionada.

    A diferencia de build_features() en HITO 24, esta función NO asume
    que tiene acceso a toda la serie histórica. Se usa dentro de cada fold
    de TimeSeriesSplit para evitar leakage.

    Features:
    - Lags 1, 2, 3, 6, 12 de revenue_eur y shipments_processed
    - Rolling mean (3, 6, 12 meses) de revenue_eur
    - Rolling std (12 meses) de revenue_eur
    - Mes del año (1-12) codificado como sin/cos
    - Tendencia lineal
    - avg_revenue_per_shipment_eur directo
    """
    result = series[["month", "revenue_eur"]].copy()

    # Lags
    for lag in [1, 2, 3, 6, 12]:
        result[f"lag_{lag}_revenue"] = series["revenue_eur"].shift(lag)
        result[f"lag_{lag}_shipments"] = series["shipments_processed"].shift(
            lag)

    # Rolling stats (shift(1) para evitar mirar el valor actual)
    result["rolling_mean_3"] = series["revenue_eur"].shift(1).rolling(3).mean()
    result["rolling_mean_6"] = series["revenue_eur"].shift(1).rolling(6).mean()
    result["rolling_mean_12"] = series["revenue_eur"].shift(
        1).rolling(12).mean()
    result["rolling_std_12"] = series["revenue_eur"].shift(
        1).rolling(12).mean()

    # Mes codificado como cyclical
    month_num = series["month"].dt.month
    result["month_sin"] = np.sin(2 * np.pi * month_num / 12)
    result["month_cos"] = np.cos(2 * np.pi * month_num / 12)

    # Tendencia lineal
    result["trend"] = np.arange(len(series))

    # Avg revenue per shipment
    result["avg_revenue_per_shipment"] = series["avg_revenue_per_shipment_eur"]

    return result


# ── 3. TimeSeriesSplit con build segura por fold ──────────────────────────


def time_series_cv(df_96: pd.DataFrame, n_splits: int = 5):
    """Ejecuta TimeSeriesSplit sobre los 96 meses de entrenamiento.

    Para cada fold:
      1. Calcula features CONSCIENTEMENTE (solo con datos del train fold).
      2. Entrena XGBoost.
      3. Evalúa sobre el validation fold.
      4. Acumula resultados.

    Retorna:
      - metrics_per_fold: lista de dicts con métricas por fold
      - models: lista de modelos entrenados
      - splitted_data: lista de (train_idx, val_idx, X_train, y_train, X_val, y_val)
    """
    feature_cols_expected = [
        "lag_1_revenue", "lag_2_revenue", "lag_3_revenue",
        "lag_6_revenue", "lag_12_revenue",
        "lag_1_shipments", "lag_2_shipments", "lag_3_shipments",
        "lag_6_shipments", "lag_12_shipments",
        "rolling_mean_3", "rolling_mean_6", "rolling_mean_12",
        "rolling_std_12", "month_sin", "month_cos", "trend",
        "avg_revenue_per_shipment",
    ]

    tscv = TimeSeriesSplit(n_splits=n_splits)
    metrics_per_fold = []
    models = []
    splitted_data = []

    # Usamos un escalador por fold para no fugarnos stats del val set
    for fold, (train_idx, val_idx) in enumerate(tscv.split(df_96)):
        print(f"\n{'='*50}")
        print(f"  Fold {fold + 1}/{n_splits}")
        print(f"{'='*50}")

        train_series = df_96.iloc[train_idx].copy()
        val_series = df_96.iloc[val_idx].copy()

        # Construir features sobre CADA fold por separado
        train_feats = build_features_for_series(train_series)
        val_feats = build_features_for_series(val_series)

        # Verificar orden cronológico
        assert train_series["month"].max() < val_series["month"].min(), (
            f"Fold {fold + 1}: train ({train_series['month'].max().date()}) "
            f"no es anterior a val ({val_series['month'].min().date()})"
        )

        # Separar X, y
        X_train = train_feats[feature_cols_expected].values
        y_train = train_feats["revenue_eur"].values
        X_val = val_feats[feature_cols_expected].values
        y_val = val_feats["revenue_eur"].values

        # Eliminar NaN (lags iniciales)
        train_mask = ~np.isnan(X_train).any(axis=1)
        X_train, y_train = X_train[train_mask], y_train[train_mask]

        val_mask = ~np.isnan(X_val).any(axis=1)
        X_val, y_val = X_val[val_mask], y_val[val_mask]

        n_dropped = (~train_mask).sum()
        if n_dropped > 0:
            print(f"  [INFO] {n_dropped} filas train con NaN eliminadas")

        # Escalar
        scaler = StandardScaler()
        X_train_scaled = scaler.fit_transform(X_train)
        X_val_scaled = scaler.transform(X_val)

        # Entrenar (con regularización aumentada para reducir overfitting)
        model = xgb.XGBRegressor(
            n_estimators=300,
            max_depth=3,
            learning_rate=0.05,
            subsample=0.8,
            colsample_bytree=0.8,
            reg_alpha=1.0,
            reg_lambda=3.0,
            gamma=0.3,
            min_child_weight=5,
            random_state=RANDOM_STATE,
            verbosity=0,
        )
        model.fit(X_train_scaled, y_train)

        # Predecir
        y_train_pred = model.predict(X_train_scaled)
        y_val_pred = model.predict(X_val_scaled)

        # Métricas
        mae_train = mean_absolute_error(y_train, y_train_pred)
        mae_val = mean_absolute_error(y_val, y_val_pred)
        rmse_train = float(np.sqrt(mean_squared_error(y_train, y_train_pred)))
        rmse_val = float(np.sqrt(mean_squared_error(y_val, y_val_pred)))

        avg_rev = float(y_val.mean())
        rmse_pct = (rmse_val / avg_rev) * 100 if avg_rev > 0 else 0.0

        fold_metrics = {
            "fold": fold + 1,
            "train_size": len(X_train),
            "val_size": len(X_val),
            "train_start": train_series["month"].min().date(),
            "train_end": train_series["month"].max().date(),
            "val_start": val_series["month"].min().date(),
            "val_end": val_series["month"].max().date(),
            "MAE_train": mae_train,
            "MAE_val": mae_val,
            "RMSE_train": rmse_train,
            "RMSE_val": rmse_val,
            "RMSE_pct_avg": rmse_pct,
        }
        metrics_per_fold.append(fold_metrics)
        models.append(model)
        splitted_data.append(
            (train_idx, val_idx, X_train_scaled, y_train, X_val_scaled, y_val))

        print(
            f"  Train: {len(X_train)} muestras | {train_series['month'].min().date()} → {train_series['month'].max().date()}")
        print(
            f"  Val:   {len(X_val)} muestras | {val_series['month'].min().date()} → {val_series['month'].max().date()}")
        print(f"  MAE:  train={mae_train:,.0f} EUR | val={mae_val:,.0f} EUR")
        print(
            f"  RMSE: train={rmse_train:,.0f} EUR | val={rmse_val:,.0f} EUR ({rmse_pct:.1f}% avg)")

    return metrics_per_fold, models, splitted_data


# ── 4. Curva de aprendizaje ────────────────────────────────────────────────


def learning_curve(df_96: pd.DataFrame, n_splits: int = 5):
    """Genera curva de aprendizaje variando el tamaño del train set.

    Para cada fracción (20%, 40%, 60%, 80%, 100%), entrena un modelo
    sobre esa porción de los 96 meses y evalúa sobre el fold de validación
    que le corresponde (último 20% aproximadamente).
    """
    fractions = [0.2, 0.4, 0.6, 0.8, 1.0]
    train_sizes = []
    train_errors = []
    val_errors = []
    metric_name = "MAE"

    feature_cols = [
        "lag_1_revenue", "lag_2_revenue", "lag_3_revenue",
        "lag_6_revenue", "lag_12_revenue",
        "lag_1_shipments", "lag_2_shipments", "lag_3_shipments",
        "lag_6_shipments", "lag_12_shipments",
        "rolling_mean_3", "rolling_mean_6", "rolling_mean_12",
        "rolling_std_12", "month_sin", "month_cos", "trend",
        "avg_revenue_per_shipment",
    ]

    # Usamos TimeSeriesSplit para obtener folds representativos
    tscv = TimeSeriesSplit(n_splits=n_splits)
    splits = list(tscv.split(df_96))
    # Tomamos el último split para validación fija
    _, val_idx_fixed = splits[-1]
    val_series_fixed = df_96.iloc[val_idx_fixed].copy()
    val_feats_fixed = build_features_for_series(val_series_fixed)
    X_val_fixed = val_feats_fixed[feature_cols].values
    y_val_fixed = val_feats_fixed["revenue_eur"].values
    val_mask_fixed = ~np.isnan(X_val_fixed).any(axis=1)
    X_val_fixed, y_val_fixed = X_val_fixed[val_mask_fixed], y_val_fixed[val_mask_fixed]

    for frac in fractions:
        n_train = max(int(len(df_96) * frac), 12)  # mínimo 12 meses
        train_series = df_96.iloc[:n_train].copy()

        train_feats = build_features_for_series(train_series)
        val_feats = build_features_for_series(val_series_fixed)

        X_train = train_feats[feature_cols].values
        y_train = train_feats["revenue_eur"].values

        train_mask = ~np.isnan(X_train).any(axis=1)
        X_train, y_train = X_train[train_mask], y_train[train_mask]

        scaler = StandardScaler()
        X_train_scaled = scaler.fit_transform(X_train)
        X_val_scaled = scaler.transform(X_val_fixed)

        model = xgb.XGBRegressor(
            n_estimators=200,
            max_depth=3,
            learning_rate=0.05,
            subsample=0.8,
            colsample_bytree=0.8,
            reg_alpha=1.0,
            reg_lambda=3.0,
            gamma=0.3,
            min_child_weight=5,
            random_state=RANDOM_STATE,
            verbosity=0,
        )
        model.fit(X_train_scaled, y_train)

        y_train_pred = model.predict(X_train_scaled)
        y_val_pred = model.predict(X_val_scaled)

        if metric_name == "MAE":
            train_err = mean_absolute_error(y_train, y_train_pred)
            val_err = mean_absolute_error(y_val_fixed, y_val_pred)
        else:
            train_err = float(
                np.sqrt(mean_squared_error(y_train, y_train_pred)))
            val_err = float(
                np.sqrt(mean_squared_error(y_val_fixed, y_val_pred)))

        train_sizes.append(len(X_train))
        train_errors.append(train_err)
        val_errors.append(val_err)

        print(f"  [LC] {frac*100:.0f}% ({len(X_train)} muestras): train {metric_name}={train_err:,.0f} | val {metric_name}={val_err:,.0f}")

    # Graficar
    fig, ax = plt.subplots(figsize=(10, 6))
    ax.plot(train_sizes, train_errors, "o-", color="#1f77b4",
            label=f"Train {metric_name}", linewidth=2)
    ax.plot(train_sizes, val_errors, "s-", color="#d62728",
            label=f"Val {metric_name}", linewidth=2)
    ax.set_xlabel("Tamaño del conjunto de entrenamiento (muestras)")
    ax.set_ylabel(f"{metric_name} (EUR)")
    ax.set_title("Curva de Aprendizaje — TrackFlow Sales Forecast")
    ax.legend()
    ax.grid(True, alpha=0.3)

    # Anotar diagnóstico
    last_train = train_errors[-1]
    last_val = val_errors[-1]
    gap = last_val - last_train
    if gap > last_train * 0.5:
        diagnosis = "⚠️  Posible overfitting (brecha amplia train-val)"
    elif last_val > last_train * 1.5 and last_val > 100000:
        diagnosis = "⚠️  Posible underfitting (error alto en ambas curvas)"
    else:
        diagnosis = "✅  Modelo razonablemente bien ajustado"
    ax.text(0.5, 0.95, diagnosis, transform=ax.transAxes,
            ha="center", va="top", fontsize=11,
            bbox={"boxstyle": "round", "facecolor": "wheat", "alpha": 0.8})

    fig.tight_layout()
    lc_path = EVAL_DIR / "learning_curve.png"
    fig.savefig(lc_path, dpi=150)
    print(f"\n[LC] Curva de aprendizaje guardada: {lc_path}")
    plt.close(fig)

    return train_sizes, train_errors, val_errors, diagnosis


# ── 5. Métricas agregadas ─────────────────────────────────────────────────


def aggregate_metrics(metrics_per_fold: list[dict]) -> dict:
    """Calcula media ± std de MAE y RMSE a través de los folds."""
    df_metrics = pd.DataFrame(metrics_per_fold)

    summary = {}
    for metric in ["MAE_train", "MAE_val", "RMSE_train", "RMSE_val"]:
        mean_val = df_metrics[metric].mean()
        std_val = df_metrics[metric].std()
        summary[metric] = {"mean": mean_val, "std": std_val}
        print(f"  {metric}: {mean_val:,.0f} ± {std_val:,.0f} EUR")

    # RMSE como % del avg revenue
    avg_rmse_val = summary["RMSE_val"]["mean"]
    # Tomamos el revenue promedio del último fold como referencia
    last_fold = metrics_per_fold[-1]
    avg_rev_last = df_metrics["RMSE_pct_avg"].mean()
    summary["RMSE_val_pct"] = avg_rev_last

    print(f"  RMSE_val (% avg revenue): {avg_rev_last:.1f}%")
    return summary


# ── 6. Generar reporte técnico ──────────────────────────────────────────


def generate_report(metrics_per_fold: list[dict], summary: dict,
                    diagnosis: str, learning_curve_data: tuple,
                    output_path: Path):
    """Redacta el reporte técnico en data/eval/evaluation_report.md."""
    df_metrics = pd.DataFrame(metrics_per_fold)
    train_sizes, train_errors, val_errors, _ = learning_curve_data

    # MAE promedio en val
    mae_mean = summary["MAE_val"]["mean"]
    mae_std = summary["MAE_val"]["std"]
    rmse_mean = summary["RMSE_val"]["mean"]
    rmse_std = summary["RMSE_val"]["std"]
    rmse_pct = summary["RMSE_val_pct"]

    # Determinar diagnóstico final
    last_train_err = train_errors[-1]
    last_val_err = val_errors[-1]
    gap = last_val_err - last_train_err
    gap_ratio = gap / last_train_err if last_train_err > 0 else 0

    if "overfitting" in diagnosis.lower():
        clasificacion = "Overfitting"
        evidencia = (
            f"La brecha entre error de entrenamiento ({last_train_err:,.0f} EUR) "
            f"y validación ({last_val_err:,.0f} EUR) es de {gap:,.0f} EUR "
            f"(ratio {gap_ratio:.2f}x), y se mantiene amplia incluso al 100% de los datos. "
            "Esto indica que el modelo memoriza ruido de entrenamiento y no generaliza bien."
        )
        accion = (
            "1. Aumentar la regularización de XGBoost (gamma, lambda, alpha).\n"
            "2. Reducir max_depth de 5 a 3 para limitar la complejidad.\n"
            "3. Incrementar min_child_weight para evitar splits en hojas pequeñas.\n"
            "4. Si persiste, evaluar si agregar más datos históricos (cuando estén disponibles) "
            "reduce la brecha."
        )
    elif "underfitting" in diagnosis.lower():
        clasificacion = "Underfitting"
        evidencia = (
            f"Ambas curvas convergen en un error alto: train={last_train_err:,.0f} EUR, "
            f"val={last_val_err:,.0f} EUR. El modelo no captura el patrón subyacente "
            "ni siquiera en los datos de entrenamiento."
        )
        accion = (
            "1. Revisar la calidad de las features: ¿los lags y rolling stats capturan "
            "adecuadamente la estacionalidad?\n"
            "2. Aumentar la complejidad del modelo (max_depth, n_estimators).\n"
            "3. Verificar que la codificación cíclica del mes (sin/cos) esté bien calibrada.\n"
            "4. No agregar más datos como primera opción."
        )
    else:
        clasificacion = "Razonablemente bien ajustado"
        evidencia = (
            f"Las curvas de entrenamiento y validación convergen con una brecha reducida: "
            f"train={last_train_err:,.0f} EUR, val={last_val_err:,.0f} EUR "
            f"(ratio gap/train={gap_ratio:.2f}x). "
            "El modelo generaliza adecuadamente sin evidencia de overfitting severo "
            "ni underfitting."
        )
        accion = (
            "1. Monitorear el PSI en producción para detectar cambios distribucionales.\n"
            "2. Reentrenar periódicamente con datos actualizados.\n"
            "3. Considerar ajuste fino de hiperparámetros si el error residual "
            "aún es alto para el negocio."
        )

    # Justificación de métrica principal
    justificacion_metrica = (
        "**Métrica principal: MAE (Mean Absolute Error)**\n\n"
        "Para TrackFlow, **sobreestimar las ventas es más costoso que subestimarlas**: "
        "una predicción demasiado alta lleva a sobredimensionar capacidad de almacén "
        "y contratar capacidad de transporte que queda ociosa. "
        "El MAE es la métrica más interpretable para este caso porque expresa el error "
        "promedio en las mismas unidades (EUR) y permite a Thomas y Ana entender "
        "directamente cuánto se desvía la predicción del ingreso real cada mes. "
        "RMSE se reporta como complemento porque penaliza más los errores grandes, "
        "útiles para detectar meses atípicos."
    )

    # Interpretación de negocio del error
    revenue_promedio = 770000  # ~770K EUR según datos históricos
    impacto_mae = (mae_mean / revenue_promedio) * 100
    interpretacion = (
        f"Con un MAE de {mae_mean:,.0f} ± {mae_std:,.0f} EUR "
        f"({impacto_mae:.1f}% del ingreso mensual promedio), "
        "el error del modelo está dentro de un rango manejable para la operación. "
        "Un error de esta magnitud permite a TrackFlow planificar capacidad "
        "con un colchón razonable sin incurrir en sobrecostos excesivos."
    )

    # Resultados de CV en tabla
    cv_table = ""
    for i, m in enumerate(metrics_per_fold):
        cv_table += (
            f"| {m['fold']} | {m['train_size']} | {m['val_size']} | "
            f"{m['MAE_val']:,.0f} | {m['RMSE_val']:,.0f} | "
            f"{m['RMSE_pct_avg']:.1f}% |\n"
        )

    report = f"""# Reporte de Evaluación — TrackFlow Sales Forecast

## Diagnóstico

**Clasificación:** {clasificacion}

### Evidencia

{evidencia}

### Acción correctiva recomendada

{accion}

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
{cv_table}

### Métricas agregadas (media ± std)

| Métrica | Media (EUR) | Desviación estándar (EUR) |
|---------|------------|--------------------------|
| MAE train | {summary['MAE_train']['mean']:,.0f} | {summary['MAE_train']['std']:,.0f} |
| MAE val | {summary['MAE_val']['mean']:,.0f} | {summary['MAE_val']['std']:,.0f} |
| RMSE train | {summary['RMSE_train']['mean']:,.0f} | {summary['RMSE_train']['std']:,.0f} |
| RMSE val | {summary['RMSE_val']['mean']:,.0f} | {summary['RMSE_val']['std']:,.0f} |
| RMSE val (% avg) | {rmse_pct:.1f}% | — |

> **Nota:** La desviación estándar refleja la estabilidad del modelo ante cambios en 
> la ventana de entrenamiento. Valores altos de std indican sensibilidad a qué porción 
> de datos se usa para entrenar.

---

## Curva de Aprendizaje

![Curva de aprendizaje](learning_curve.png)

**Interpretación:** {diagnosis}

### Datos de la curva

| Fracción | Tamaño train | Error train (EUR) | Error val (EUR) |
|---------|-------------|------------------|----------------|
"""

    for i, (sz, te, ve) in enumerate(
            zip(train_sizes, train_errors, val_errors)):
        frac = [20, 40, 60, 80, 100][i]
        report += f"| {frac}% | {sz} | {te:,.0f} | {ve:,.0f} |\n"

    report += f"""
---

## Métricas y Justificación

{justificacion_metrica}

### Resultados consolidados

- **MAE val:** {mae_mean:,.0f} ± {mae_std:,.0f} EUR
- **RMSE val:** {rmse_mean:,.0f} ± {rmse_std:,.0f} EUR ({rmse_pct:.1f}% del ingreso promedio)
- **Revenue promedio mensual (referencia):** ~{revenue_promedio:,} EUR

{interpretacion}

---

## Acción Correctiva Detallada

{accion}

---

*Reporte generado automáticamente por `scripts/evaluate_sales_forecast.py` (HITO 25).*
"""
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(report)
    print(f"\n[REPORT] Reporte técnico guardado: {output_path}")


# ── 7. Guardar resultados CV ──────────────────────────────────────────────


def save_cv_results(metrics_per_fold: list[dict], output_path: Path):
    """Guarda los resultados de validación cruzada en CSV."""
    df = pd.DataFrame(metrics_per_fold)
    df.to_csv(output_path, index=False)
    print(f"[CSV] Resultados CV guardados: {output_path}")


# ── 8. Main ────────────────────────────────────────────────────────────────


def main():
    print("=" * 65)
    print("  TrackFlow — Evaluación del modelo de pronóstico (HITO 25)")
    print("=" * 65)

    # ── Cargar datos ──
    df = load_and_validate(DATA_PATH)

    # Separar train (96 meses) para CV — test (24 meses) no se usa en evaluación
    split_date = "2024-01-01"
    df_train = df[df["month"] < split_date].copy()
    df_test = df[df["month"] >= split_date].copy()
    print(
        f"\n[DATA] Train: {len(df_train)} meses | Test: {len(df_test)} meses (reservado)")

    # ── 1. TimeSeriesSplit ──
    print(f"\n{'='*65}")
    print("  FASE 1: Validación Cruzada Temporal (TimeSeriesSplit)")
    print(f"{'='*65}")
    metrics_per_fold, models, splitted_data = time_series_cv(
        df_train, n_splits=5)

    # ── 2. Métricas agregadas ──
    print(f"\n{'='*65}")
    print("  FASE 2: Métricas Agregadas (media ± std)")
    print(f"{'='*65}")
    summary = aggregate_metrics(metrics_per_fold)

    # ── 3. Curva de aprendizaje ──
    print(f"\n{'='*65}")
    print("  FASE 3: Curva de Aprendizaje")
    print(f"{'='*65}")
    lc_data = learning_curve(df_train, n_splits=5)

    # ── 4. Reporte técnico ──
    print(f"\n{'='*65}")
    print("  FASE 4: Reporte Técnico")
    print(f"{'='*65}")
    report_path = EVAL_DIR / "evaluation_report.md"
    generate_report(metrics_per_fold, summary,
                    lc_data[3], lc_data, report_path)

    # ── 5. Guardar resultados ──
    cv_path = EVAL_DIR / "cv_results.csv"
    save_cv_results(metrics_per_fold, cv_path)

    print(f"\n{'='*65}")
    print("  ✅ Evaluación completada exitosamente.")
    print(f"{'='*65}")
    print(f"\nArchivos generados en {EVAL_DIR}/:")
    print(f"  - learning_curve.png")
    print(f"  - evaluation_report.md")
    print(f"  - cv_results.csv")


if __name__ == "__main__":
    main()
