"""Celery async task queue for TrackFlow (HITO 23).

Broker:     Redis (default ``redis://localhost:6379/0`` via ``REDIS_URL`` env).
Backend:    Redis (same URL).
Dead Letter: Tasks that exhaust ``max_retries`` are recorded to the database
             table ``dead_letter_entry`` for observability and manual replay.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from typing import Any

from celery import Celery, Task
from sqlmodel import Field, Session, SQLModel

from services.api.database import engine

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logger = logging.getLogger("trackflow.celery")

# ---------------------------------------------------------------------------
# Broker / Backend configuration
# ---------------------------------------------------------------------------
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

celery_app = Celery(
    "trackflow",
    broker=REDIS_URL,
    backend=REDIS_URL,
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    task_time_limit=600,       # 10 minutes max
    task_soft_time_limit=540,  # warn at 9 minutes
    result_expires=86400,      # keep results for 1 day
)

# ---------------------------------------------------------------------------
# Dead Letter Queue — database model
# ---------------------------------------------------------------------------


class DeadLetterEntry(SQLModel, table=True):
    """Record of a task that exhausted its retries (DLQ)."""

    __tablename__ = "dead_letter_entry"

    id: int | None = Field(default=None, primary_key=True)
    task_id: str = Field(index=True)
    task_name: str
    attempt: int
    error_message: str
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
    )


def _ensure_dlq_table() -> None:
    """Idempotently create the dead_letter_entry table."""
    SQLModel.metadata.create_all(engine, tables=[DeadLetterEntry.__table__])


def _record_dlq(
    task_id: str,
    task_name: str,
    attempt: int,
    error_message: str,
) -> None:
    """Persist a dead-letter record."""
    try:
        with Session(engine) as session:
            session.add(DeadLetterEntry(
                task_id=task_id,
                task_name=task_name,
                attempt=attempt,
                error_message=error_message,
            ))
            session.commit()
    except Exception as exc:
        logger.error("DLQ write failed: %s", exc)


# ---------------------------------------------------------------------------
# Base task with auto-DLQ and logging
# ---------------------------------------------------------------------------


class TrackFlowTask(Task):
    """Base task that logs lifecycle events and records DLQ entries on failure.

    On the third consecutive failure (``request.retries == max_retries - 1``),
    the task is NOT re-queued — Celery raises ``MaxRetriesExceededError``.
    We catch that in ``on_failure`` and persist the dead-letter record.
    """

    abstract = True

    def on_failure(self, exc: Exception, task_id: str, args: list[Any],
                   kwargs: dict[str, Any], einfo: Any) -> None:
        """Log failure and record DLQ entry when retries are exhausted."""
        request = self.request
        attempt = request.retries + 1  # 1-based
        duration = time.time() - getattr(self, "_start_time", time.time())

        logger.error(
            "task=%s task_id=%s attempt=%d duration=%.2fs status=failure "
            "error=%s",
            self.name, task_id, attempt, duration, exc,
        )

        # Record DLQ entry when max_retries is reached
        max_retries = self.max_retries or 3
        if attempt >= max_retries:
            _record_dlq(
                task_id=task_id,
                task_name=self.name,
                attempt=attempt,
                error_message=f"{type(exc).__name__}: {exc}",
            )
            logger.warning(
                "DLQ task=%s task_id=%s exhausted after %d attempts",
                self.name, task_id, attempt,
            )

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self._start_time = time.time()
        result = super().__call__(*args, **kwargs)
        duration = time.time() - self._start_time
        logger.info(
            "task=%s task_id=%s duration=%.2fs status=success",
            self.name, self.request.id, duration,
        )
        return result


# ---------------------------------------------------------------------------
# Task: run the reporting ETL pipeline asynchronously
# ---------------------------------------------------------------------------


@celery_app.task(
    bind=True,
    base=TrackFlowTask,
    max_retries=3,
    default_retry_delay=30,   # first retry after 30 seconds
    autoretry_for=(Exception,),
    retry_backoff=True,        # exponential backoff (30, 60, 120…)
    retry_backoff_max=300,     # cap at 5 minutes
    retry_jitter=True,         # add random jitter to avoid thundering herd
)
def run_reporting_pipeline(
    self: TrackFlowTask,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Execute the weekly reporting ETL pipeline as a Celery task.

    This is the heavy operation that was previously synchronous in
    ``POST /reporting/pipeline-runs``.

    Parameters
    ----------
    start_date : str, optional
        ISO-8601 start date. Defaults to 7 days ago.
    end_date : str, optional
        ISO-8601 end date. Defaults to now UTC.

    Returns
    -------
    dict
        Pipeline summary with ``processed_events``, ``rows_written``, etc.
    """
    # Import here to avoid circular imports at module level
    from services.reporting.pipeline_v2 import run_pipeline_flow

    logger.info(
        "task=%s task_id=%s start=%s end=%s",
        "run_reporting_pipeline", self.request.id, start_date, end_date,
    )

    result = run_pipeline_flow(start_date=start_date, end_date=end_date)

    if result.get("status") == "error":
        raise RuntimeError(result.get(
            "error", "Pipeline returned error status"))

    return result


# ---------------------------------------------------------------------------
# Ensure DLQ table exists at import time (idempotent)
# ---------------------------------------------------------------------------
_ensure_dlq_table()
