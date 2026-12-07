"""Infrastructure database services for TrackFlow.

Provides the canonical ``engine``, session factory, schema-migration helpers,
and table-creation utilities used by the API, pipeline, Celery workers, and
scripts.

Dependency direction
--------------------
``services/database.py`` is the **infrastructure layer**.  It must **never**
import from ``services.api.*``.  API-specific bootstrapping (e.g. registering
API SQLModel tables) lives in ``services/api/database.py`` which re-exports
everything from here.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Generator

from sqlalchemy import inspect, text
from sqlmodel import Session, SQLModel, create_engine
from tinydb import TinyDB


# ---------------------------------------------------------------------------
# Engine creation
# ---------------------------------------------------------------------------

def _load_dotenv_if_present() -> None:
    """Idempotently load ``.env`` into ``os.environ`` (no override)."""
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"").strip("'")
        os.environ.setdefault(key, value)


def _database_url() -> str:
    """Resolve the active database URL from environment variables.

    Precedence
    ----------
    1. ``SUPABASE_DATABASE_URL``
    2. ``DATABASE_URL``
    3. ``INVENTORY_DATABASE_URL``
    4. ``sqlite:///./data/trackflow_inventory.db`` (fallback)
    """
    _load_dotenv_if_present()
    database_url = (
        os.getenv("SUPABASE_DATABASE_URL", "").strip()
        or os.getenv("DATABASE_URL", "").strip()
        or os.getenv("INVENTORY_DATABASE_URL", "").strip()
        or "sqlite:///./data/trackflow_inventory.db"
    )
    if database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql://", 1)
    if database_url.startswith("postgresql://"):
        return database_url.replace(
            "postgresql://", "postgresql+psycopg://", 1
        )
    return database_url


def _make_engine():
    """Build a SQLAlchemy engine from the active database URL."""
    url = _database_url()
    if url.startswith("sqlite"):
        Path("data").mkdir(parents=True, exist_ok=True)
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url, pool_pre_ping=True)


# Singleton engine — imported by every module that needs database access.
engine = _make_engine()


# ---------------------------------------------------------------------------
# Session helper
# ---------------------------------------------------------------------------

def get_db() -> Generator[Session, None, None]:
    """FastAPI-compatible dependency that yields a SQLModel session."""
    with Session(engine) as session:
        yield session


# ---------------------------------------------------------------------------
# TinyDB path (operator credentials)
# ---------------------------------------------------------------------------

def _tinydb_path() -> Path:
    """Return (and ensure parent exists for) the TinyDB JSON file."""
    path = Path(os.getenv("TINYDB_PATH", "./data/tinydb.json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# Schema migrations (raw SQL — no model imports needed)
# ---------------------------------------------------------------------------

def _ensure_sku_columns() -> None:
    """Add SKU columns before ``create_all`` tries to create indexes on them."""
    inspector = inspect(engine)
    if "sku" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("sku")}
    with engine.begin() as connection:
        if "client_id" not in columns:
            connection.execute(
                text("ALTER TABLE sku ADD COLUMN client_id VARCHAR"))
        if "threshold_quantity" not in columns:
            connection.execute(
                text("ALTER TABLE sku ADD COLUMN threshold_quantity INTEGER"))


def _migrate_inventory_schema() -> None:
    """Apply additive SQLite-compatible columns and canonical client backfill."""
    inspector = inspect(engine)
    if "sku" not in inspector.get_table_names():
        return
    with engine.begin() as connection:
        rows = connection.execute(
            text("SELECT DISTINCT client_name FROM sku WHERE client_id IS NULL")
        ).all()
        for (client_name,) in rows:
            normalized = str(client_name).strip().casefold()
            if not normalized:
                continue
            existing = connection.execute(
                text("SELECT id FROM inventoryclient WHERE normalized_name = :name"),
                {"name": normalized},
            ).first()
            if existing is None:
                import uuid

                client_id = str(uuid.uuid5(uuid.NAMESPACE_URL,
                                f"trackflow-client:{normalized}"))
                connection.execute(
                    text(
                        "INSERT INTO inventoryclient (id, name, normalized_name) "
                        "VALUES (:id, :name, :normalized)"
                    ),
                    {"id": client_id, "name": str(
                        client_name).strip(), "normalized": normalized},
                )
            else:
                client_id = existing[0]
            connection.execute(
                text(
                    "UPDATE sku SET client_id = :client_id "
                    "WHERE client_id IS NULL AND client_name = :client_name"
                ),
                {"client_id": client_id, "client_name": client_name},
            )


def _ensure_telemetry_indexes() -> None:
    """Create GIN index on tags (PostgreSQL) or b-tree (SQLite)."""
    inspector = inspect(engine)
    if "telemetry_events" not in inspector.get_table_names():
        return
    existing = {idx["name"]
                for idx in inspector.get_indexes("telemetry_events")}
    dialect = engine.dialect.name
    if dialect == "postgresql":
        # Older installations may have created tags as PostgreSQL ``json``.
        # GIN has no default operator class for that type; normalize it to
        # JSONB before attempting to create the index. The cast is lossless
        # for valid JSON values.
        tags_column = next(
            (
                column
                for column in inspector.get_columns("telemetry_events")
                if column["name"] == "tags"
            ),
            None,
        )
        if tags_column is not None and getattr(
            tags_column["type"], "__visit_name__", ""
        ).lower() == "json":
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE telemetry_events "
                        "ALTER COLUMN tags TYPE JSONB USING tags::jsonb"
                    )
                )

    with engine.begin() as connection:
        if "ix_telemetry_events_tags" not in existing:
            if dialect == "sqlite":
                connection.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_telemetry_events_tags "
                        "ON telemetry_events (tags)"
                    )
                )
            else:
                connection.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_telemetry_events_tags "
                        "ON telemetry_events USING GIN (tags)"
                    )
                )


# ---------------------------------------------------------------------------
# Reporting & job-runner table bootstrap (no API models)
# ---------------------------------------------------------------------------

def ensure_reporting_tables() -> None:
    """Create/upgrade reporting and job-runner tables only.

    Unlike ``services.api.database.create_db_and_tables()``, this function
    does **not** register API-layer SQLModel tables (SKU, StockEntry, …).
    It is safe to call from the ETL pipeline, Celery workers, or any
    non-API process.
    """
    from services.reporting.models import (  # noqa: F401
        PipelineRunLog,
        WeeklyWarehouseClientPerformance,
    )
    from services.job_runner import JobRun  # noqa: F401

    _ensure_sku_columns()
    SQLModel.metadata.create_all(engine)
    _migrate_inventory_schema()
    _ensure_telemetry_indexes()
