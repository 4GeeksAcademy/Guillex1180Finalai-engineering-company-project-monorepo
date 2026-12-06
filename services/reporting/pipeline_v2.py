"""Backward-compatible import for the data-pipelines implementation.

The canonical ETL now lives in ``data.pipelines.pipeline``.
"""

from __future__ import annotations

import sys

from data.pipelines import pipeline as _pipeline

sys.modules[__name__] = _pipeline
