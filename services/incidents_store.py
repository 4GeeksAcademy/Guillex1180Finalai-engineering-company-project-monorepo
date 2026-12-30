"""Persistent incident store backed by TinyDB (seeded from CSV).

Provides CRUD-like read access to incidents loaded from ``incidents-trackflow.txt``
so the agent tool can query real data via TinyDB instead of parsing CSV every time.
"""

from __future__ import annotations

import csv
import io
import logging
from datetime import date
from pathlib import Path
from typing import Any

from tinydb import TinyDB

from services.database import _tinydb_path

logger = logging.getLogger(__name__)

_INCIDENTS_CSV = Path(__file__).resolve().parents[1] / "incidents-trackflow.txt"
_INCIDENTS_TABLE = "incidents"


# ---------------------------------------------------------------------------
# Schema helpers
# ---------------------------------------------------------------------------

KEYS = (
    "incident_id", "date", "country", "customer_type", "tracking_number",
    "carrier", "category", "description", "status", "customer_email",
    "satisfaction_score",
)


def _normalise(val: str | None) -> str:
    return "" if val is None else val.strip()


def _parse_row(row: dict[str, str | None]) -> dict[str, str]:
    """Parse a CSV row into a clean dict with defaults for missing fields."""
    return {
        "incident_id": _normalise(row.get("incident_id", "")),
        "date": _normalise(row.get("date", "")),
        "country": _normalise(row.get("country", "")),
        "customer_type": _normalise(row.get("customer_type", "")),
        "tracking_number": _normalise(row.get("tracking_number", "")),
        "carrier": _normalise(row.get("carrier", "")),
        "category": _normalise(row.get("category", "")),
        "description": _normalise(row.get("description", "")),
        "status": _normalise(row.get("status", "")),
        "customer_email": _normalise(row.get("customer_email", "")),
        "satisfaction_score": _normalise(row.get("satisfaction_score", "")),
    }


# ---------------------------------------------------------------------------
# Seed
# ---------------------------------------------------------------------------

def seed_incidents(csv_path: Path = _INCIDENTS_CSV) -> int:
    """Load incidents CSV into TinyDB (idempotent — skips if already seeded).

    Returns the number of inserted records.
    """
    with TinyDB(_tinydb_path()) as db:
        table = db.table(_INCIDENTS_TABLE)
        if len(table) > 0:
            logger.info("Incidents table already seeded (%d records)", len(table))
            return 0

    if not csv_path.exists():
        logger.warning("Incidents CSV not found at %s — skipping seed", csv_path)
        return 0

    raw = csv_path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        logger.error("Incidents CSV is not UTF-8 encoded")
        return 0

    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    records = [_parse_row(row) for row in reader if row]

    with TinyDB(_tinydb_path()) as db:
        table = db.table(_INCIDENTS_TABLE)
        table.insert_multiple(records)
        logger.info("Seeded %d incidents into TinyDB", len(records))

    return len(records)


# ---------------------------------------------------------------------------
# Read operations
# ---------------------------------------------------------------------------

def get_incident(incident_id: str) -> dict[str, Any] | None:
    """Return a single incident by its ``incident_id`` (e.g. ``TRF-0000001``)."""
    with TinyDB(_tinydb_path()) as db:
        table = db.table(_INCIDENTS_TABLE)
        result = table.get(lambda doc: doc.get("incident_id") == incident_id)
        return dict(result) if result else None


def list_incidents(
    status: str | None = None,
    category: str | None = None,
    country: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Return incidents with optional filters.

    Results are sorted by date descending (most recent first).
    """
    with TinyDB(_tinydb_path()) as db:
        table = db.table(_INCIDENTS_TABLE)

        def _match(doc: dict[str, Any]) -> bool:
            if status and doc.get("status", "").upper() != status.upper():
                return False
            if category and doc.get("category", "").upper() != category.upper():
                return False
            if country and doc.get("country", "").upper() != country.upper():
                return False
            return True

        matched = [dict(doc) for doc in table if _match(doc)]
        # Sort by date descending
        matched.sort(key=lambda d: d.get("date", ""), reverse=True)
        return matched[offset: offset + limit]


def count_incidents(
    status: str | None = None,
    category: str | None = None,
    country: str | None = None,
) -> int:
    """Return the number of incidents matching the given filters."""
    with TinyDB(_tinydb_path()) as db:
        table = db.table(_INCIDENTS_TABLE)

        def _match(doc: dict[str, Any]) -> bool:
            if status and doc.get("status", "").upper() != status.upper():
                return False
            if category and doc.get("category", "").upper() != category.upper():
                return False
            if country and doc.get("country", "").upper() != country.upper():
                return False
            return True

        return sum(1 for doc in table if _match(doc))


# ---------------------------------------------------------------------------
# Auto-seed on import (idempotent)
# ---------------------------------------------------------------------------

def ensure_incidents_seeded() -> None:
    """Idempotent seed — safe to call at startup."""
    with TinyDB(_tinydb_path()) as db:
        table = db.table(_INCIDENTS_TABLE)
        if len(table) > 0:
            return
    seed_incidents()