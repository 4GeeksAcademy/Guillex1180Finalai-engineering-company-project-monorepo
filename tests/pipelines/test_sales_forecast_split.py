"""Tests unitarios para HITO 24 — Split 8/2 años del modelo de pronóstico.

Cobertura
---------
- Test de que el split produce exactamente 96 meses de train y 24 de test
- Test de que el split respeta el orden cronológico (train < test)
- Test de que no hay meses faltantes entre train y test
- Test de que revenue_eur > 0 en todo el dataset
- Test de que la columna market = "consolidated" en todas las filas
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DATA_PATH = REPO_ROOT / "data" / "raw" / "trackflow_sales.csv"
SPLIT_DATE = "2024-01-01"
TRAIN_YEARS = 8
TEST_YEARS = 2


@pytest.fixture(scope="module")
def df() -> pd.DataFrame:
    """Carga el dataset completo, filtra consolidated."""
    _df = pd.read_csv(DATA_PATH, parse_dates=["month"])
    _df = _df[_df["market"] == "consolidated"].copy()
    _df = _df.sort_values("month").reset_index(drop=True)
    return _df


@pytest.fixture(scope="module")
def train_test(df: pd.DataFrame):
    """Aplica el split 8/2 años."""
    train = df[df["month"] < SPLIT_DATE].copy()
    test = df[df["month"] >= SPLIT_DATE].copy()
    return train, test


class TestSplitYears8_2:
    """Validación del split temporal 8 años train / 2 años test."""

    def test_split_shapes(self, train_test):
        """El split debe producir 96 filas train y 24 test."""
        train, test = train_test
        assert len(train) == 96, (
            f"Train debe tener 96 meses (8 años), obtuvo {len(train)}"
        )
        assert len(test) == 24, (
            f"Test debe tener 24 meses (2 años), obtuvo {len(test)}"
        )

    def test_split_dates(self, train_test):
        """Train debe ser cronológicamente anterior a test."""
        train, test = train_test
        assert train["month"].max() < test["month"].min(), (
            f"Train termina {train['month'].max().date()} pero test "
            f"empieza {test['month'].min().date()}"
        )

    def test_split_contiguity(self, df):
        """No debe haber meses faltantes entre train y test."""
        all_months = pd.date_range(
            df["month"].min(), df["month"].max(), freq="MS"
        )
        missing = all_months.difference(df["month"])
        assert len(missing) == 0, (
            f"Meses faltantes en el dataset: {missing.tolist()}"
        )


class TestDataIntegrity:
    """Validación de integridad del dataset."""

    def test_revenue_positive(self, df):
        """Todos los revenue_eur deben ser positivos."""
        assert (df["revenue_eur"] > 0).all(), (
            "Existen filas con revenue_eur <= 0"
        )

    def test_all_consolidated(self, df):
        """Todas las filas deben tener market = 'consolidated'."""
        assert (df["market"] == "consolidated").all(), (
            "Existen filas con market distinto de 'consolidated'"
        )

    def test_total_rows(self, df):
        """El dataset debe tener exactamente 120 filas (10 años × 12 meses)."""
        assert len(df) == 120, (
            f"Dataset debe tener 120 filas, obtuvo {len(df)}"
        )

    def test_date_range(self, df):
        """El rango de fechas debe ser 2016-01 a 2025-12."""
        assert df["month"].min() == pd.Timestamp("2016-01-01"), (
            f"Fecha inicial esperada 2016-01-01, obtuvo {df['month'].min().date()}"
        )
        assert df["month"].max() == pd.Timestamp("2025-12-01"), (
            f"Fecha final esperada 2025-12-01, obtuvo {df['month'].max().date()}"
        )
