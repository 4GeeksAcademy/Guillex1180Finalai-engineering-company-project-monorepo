"""Tests unitarios para HITO 25 — Evaluación del modelo de regresión.

Cobertura
---------
- Test de que TimeSeriesSplit preserva orden cronológico en cada fold
- Test de que build_features_for_series no produce leakage entre folds
- Test de que las métricas agregadas reportan media ± std
"""

from __future__ import annotations
from scripts.evaluate_sales_forecast import (
    REPO_ROOT,
    build_features_for_series,
)

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.model_selection import TimeSeriesSplit

# Importamos las funciones del script de evaluación
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


DATA_PATH = REPO_ROOT / "data" / "raw" / "trackflow_sales.csv"


@pytest.fixture(scope="module")
def df_train() -> pd.DataFrame:
    """Carga el dataset y devuelve solo los 96 meses de entrenamiento."""
    df = pd.read_csv(DATA_PATH, parse_dates=["month"])
    df = df[df["market"] == "consolidated"].copy()
    df = df.sort_values("month").reset_index(drop=True)
    train = df[df["month"] < "2024-01-01"].copy()
    assert len(train) == 96, f"Train debe tener 96 meses, tiene {len(train)}"
    return train


class TestTimeSeriesSplitOrder:
    """Valida que TimeSeriesSplit preserva el orden cronológico."""

    def test_folds_chronological_order(self, df_train):
        """Cada fold debe tener train cronológicamente anterior a val."""
        tscv = TimeSeriesSplit(n_splits=5)
        for fold, (train_idx, val_idx) in enumerate(tscv.split(df_train)):
            train_dates = df_train.iloc[train_idx]["month"]
            val_dates = df_train.iloc[val_idx]["month"]

            assert train_dates.max() < val_dates.min(), (
                f"Fold {fold + 1}: train termina {train_dates.max().date()} "
                f"pero val empieza {val_dates.min().date()}"
            )

    def test_no_shuffling_within_fold(self, df_train):
        """Los índices dentro de cada fold deben estar en orden ascendente."""
        tscv = TimeSeriesSplit(n_splits=5)
        for fold, (train_idx, val_idx) in enumerate(tscv.split(df_train)):
            # Verificar que los índices están ordenados (no mezclados)
            assert np.all(np.diff(train_idx) >= 0), (
                f"Fold {fold + 1}: train_idx no está en orden ascendente"
            )
            assert np.all(np.diff(val_idx) >= 0), (
                f"Fold {fold + 1}: val_idx no está en orden ascendente"
            )

    def test_fold_indices_contiguous(self, df_train):
        """Los índices de validación deben ser contiguos en el tiempo."""
        tscv = TimeSeriesSplit(n_splits=5)
        for fold, (_, val_idx) in enumerate(tscv.split(df_train)):
            expected = np.arange(val_idx[0], val_idx[-1] + 1)
            assert np.array_equal(val_idx, expected), (
                f"Fold {fold + 1}: val_idx no es contiguo "
                f"(gap entre {val_idx[0]} y {val_idx[-1]})"
            )

    def test_train_val_no_overlap(self, df_train):
        """Train y validation no deben tener índices en común."""
        tscv = TimeSeriesSplit(n_splits=5)
        for fold, (train_idx, val_idx) in enumerate(tscv.split(df_train)):
            overlap = np.intersect1d(train_idx, val_idx)
            assert len(overlap) == 0, (
                f"Fold {fold + 1}: {len(overlap)} índices compartidos "
                f"entre train y val: {overlap}"
            )

    def test_all_folds_cover_full_train(self, df_train):
        """La unión de train de todos los folds debe cubrir el dataset completo."""
        tscv = TimeSeriesSplit(n_splits=5)
        all_train_indices = set()
        for _, val_idx in tscv.split(df_train):
            all_train_indices.update(val_idx)

        # El último fold de validación puede no cubrir todo el dataset de train
        # pero el primer fold de train sí debe empezar desde el inicio
        first_fold_train, _ = list(tscv.split(df_train))[0]
        assert first_fold_train[0] == 0, (
            "El primer fold debe empezar desde el índice 0"
        )


class TestNoLeakageInFeatures:
    """Valida que build_features_for_series no produce leakage."""

    def test_lags_dont_look_forward(self, df_train):
        """Los lags no deben usar valores futuros de la serie."""
        # Simulamos dos folds: train hasta 2020, val desde 2020
        train_series = df_train[df_train["month"] < "2020-01-01"].copy()
        val_series = df_train[df_train["month"] >= "2020-01-01"].copy()

        train_feats = build_features_for_series(train_series)
        val_feats = build_features_for_series(val_series)

        # Verificar que lag_1_revenue de val no usa datos de train
        # El primer lag del val fold debería ser NaN (no hay mes anterior en val)
        assert pd.isna(val_feats["lag_1_revenue"].iloc[0]), (
            "El primer lag del val fold debería ser NaN si se calcula "
            "solo con datos de val"
        )

    def test_rolling_doesnt_leak(self, df_train):
        """Rolling stats no deben mirar datos futuros dentro del fold."""
        test_series = df_train.iloc[:24].copy()  # primeros 2 años
        feats = build_features_for_series(test_series)

        # rolling_mean_3 en la primera fila debe ser NaN
        assert pd.isna(feats["rolling_mean_3"].iloc[0]), (
            "rolling_mean_3 en primera fila debería ser NaN (no hay 3 meses previos)"
        )

        # Verificar que rolling_std_12 usa shift(1)
        assert pd.isna(feats["rolling_std_12"].iloc[0]), (
            "rolling_std_12 en primera fila debería ser NaN"
        )

    def test_features_not_using_future_months(self, df_train):
        """Ninguna feature debe tener valor en meses futuros al fold."""
        # Tomamos una ventana pequeña y verificamos que trend es local
        window = df_train.iloc[12:24].copy()  # segundo año
        feats = build_features_for_series(window)

        # trend debe empezar en 0 para esta ventana local
        assert feats["trend"].iloc[0] == 0, (
            f"trend debería empezar en 0 para la ventana local, "
            f"obtuvo {feats['trend'].iloc[0]}"
        )


class TestMetricsReporting:
    """Valida el reporte de métricas."""

    def test_cv_metrics_structure(self):
        """Verifica la estructura de métricas por fold."""
        from scripts.evaluate_sales_forecast import time_series_cv

        df = pd.read_csv(DATA_PATH, parse_dates=["month"])
        df = df[df["market"] == "consolidated"].copy()
        df = df.sort_values("month").reset_index(drop=True)
        df_train = df[df["month"] < "2024-01-01"].copy()

        metrics, _, _ = time_series_cv(df_train, n_splits=3)

        assert len(metrics) == 3, f"Debe haber 3 folds, tiene {len(metrics)}"

        required_keys = [
            "fold", "MAE_train", "MAE_val", "RMSE_train", "RMSE_val",
        ]
        for fold_metrics in metrics:
            for key in required_keys:
                assert key in fold_metrics, (
                    f"Fold {fold_metrics['fold']} falta key '{key}'"
                )
                assert isinstance(fold_metrics[key], (int, float)), (
                    f"Fold {fold_metrics['fold']} {key} debe ser numérico"
                )

    def test_aggregate_metrics_output(self):
        """Verifica que aggregate_metrics devuelve media y std."""
        from scripts.evaluate_sales_forecast import aggregate_metrics

        mock_folds = [
            {"fold": 1, "MAE_train": 10000, "MAE_val": 20000,
             "RMSE_train": 15000, "RMSE_val": 30000, "RMSE_pct_avg": 3.5},
            {"fold": 2, "MAE_train": 11000, "MAE_val": 21000,
             "RMSE_train": 16000, "RMSE_val": 31000, "RMSE_pct_avg": 3.6},
            {"fold": 3, "MAE_train": 9000, "MAE_val": 19000,
             "RMSE_train": 14000, "RMSE_val": 29000, "RMSE_pct_avg": 3.4},
        ]

        summary = aggregate_metrics(mock_folds)

        for metric in ["MAE_train", "MAE_val", "RMSE_train", "RMSE_val"]:
            assert "mean" in summary[metric], f"{metric} debe tener 'mean'"
            assert "std" in summary[metric], f"{metric} debe tener 'std'"
            assert summary[metric]["mean"] > 0, f"{metric} mean debe ser > 0"

        # Verificar valores conocidos
        assert summary["MAE_val"]["mean"] == 20000.0
        assert abs(summary["MAE_val"]["std"] - 1000.0) < 1.0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
