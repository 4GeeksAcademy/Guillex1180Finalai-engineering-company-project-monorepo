"""API-layer database bootstrapping for TrackFlow.

Re-exports all infrastructure from ``services.database`` and adds
API-specific table registration (SKU, StockEntry, StockExit, …) via
``create_db_and_tables()``.

Dependency direction
--------------------
``services/api/database.py`` imports from ``services.database`` (infra layer).
It never the other way around.
"""

from __future__ import annotations

from services.database import (
    _ensure_sku_columns,
    _ensure_telemetry_indexes,
    _load_dotenv_if_present,
    _migrate_inventory_schema,
    _tinydb_path,
    _database_url,
    _make_engine,
    engine,
    get_db,
)


def create_db_and_tables() -> None:
    """Register all SQLModel tables (API + reporting) and run migrations.

    Unlike ``services.database.ensure_reporting_tables()``, this function
    also registers API-layer models (SKU, StockEntry, StockExit, …) so it
    is the correct choice when bootstrapping the FastAPI application.
    """
    from services.api.models import (  # noqa: F401
        InventoryAudit,
        InventoryClient,
        SKU,
        StockEntry,
        StockExit,
        TelemetryEvent,
        TelemetryRecord,
    )
    from services.reporting.models import (  # noqa: F401
        PipelineRunLog,
        WeeklyWarehouseClientPerformance,
    )
    from services.job_runner import JobRun  # noqa: F401

    from sqlmodel import SQLModel

    _ensure_sku_columns()
    SQLModel.metadata.create_all(engine)
    _migrate_inventory_schema()
    _ensure_telemetry_indexes()


def provision_bootstrap_user() -> None:
    """Retained as a no-op for compatibility with the existing API lifespan.

    Account provisioning must use the public registration or an explicit
    administrative operation; bearer-token bootstrap records are not JWT users.
    """
    return None
